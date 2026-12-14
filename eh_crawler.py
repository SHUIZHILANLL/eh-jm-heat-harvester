# -*- coding: utf-8 -*-
"""
E-Hentai 元数据 + 热度采集器（带节点池轮换、断点续爬、热度结算）

链路：列表页 → gid/token → api.php 批量元数据(25/次) → 详情页补 favcount → SQLite → 热度榜

用法：
    python eh_crawler.py --smoke                        # 冒烟：1 页 + 1 批 + 3 个详情
    python eh_crawler.py --pages 5                      # 首页列表 5 页
    python eh_crawler.py --tags "language:chinese" --pages 10
    python eh_crawler.py --top 20 --csv top20.csv       # 只结算热度并导出

cookie（exhentai 必填）放同目录 cookies.txt，格式：ipb_member_id=xxx; ipb_pass_hash=yyy; igneous=zzz
"""
from __future__ import annotations

import argparse
import csv
import math
import os
import re
import sqlite3
import sys
import time
from urllib.parse import urlencode

import requests

from proxy_pool import ProxyPool

BASE = "https://e-hentai.org"
API = "https://api.e-hentai.org/api.php"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "eh.db")
COOKIE_FILE = os.path.join(HERE, "cookies.txt")

LIST_RE = re.compile(r"/g/(\d+)/([0-9a-f]{10})/")
# e-hentai 首页/搜索页不认 ?page=N（永远返回最新 25 条），真实分页是游标 ?next=<gid>
NEXT_RE = re.compile(r'href="[^"]*[?&]next=(\d+)[^"]*"')
FAV_RE = re.compile(r'id="favcount"[^>]*>\s*([\d,]+)')
RATE_RE = re.compile(r'id="rating_label"[^>]*>\s*([\d.]+)')
BAN_RE = re.compile(r"temporarily banned|excessive pageloads|banned due to|excessive request rate", re.I)
EXCESS_RE = re.compile(r"Excessive request rate", re.I)


def _single_instance(name):
    """文件锁保证单实例：抢不到锁说明已有同通道进程在跑，直接退出"""
    import os as _os
    _dir = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "logs")
    _os.makedirs(_dir, exist_ok=True)
    _path = _os.path.join(_dir, f"{name}.lock")
    _f = open(_path, "a+")
    try:
        import msvcrt
        msvcrt.locking(_f.fileno(), msvcrt.LK_NBLCK, 1)
    except Exception:
        print(f"[single-instance] {name} 已有实例在跑，本进程退出", flush=True)
        raise SystemExit(0)
    return _f

DDL = """
CREATE TABLE IF NOT EXISTS gallery(
  gid INTEGER PRIMARY KEY, token TEXT, title TEXT, title_jpn TEXT,
  category TEXT, uploader TEXT, posted INTEGER, filecount INTEGER,
  rating REAL, torrents INTEGER, favs INTEGER, tags TEXT,
  detail_ts INTEGER DEFAULT 0, raw TEXT);
CREATE TABLE IF NOT EXISTS snapshot(
  gid INTEGER, ts INTEGER, favs INTEGER, rating REAL,
  PRIMARY KEY(gid, ts));
CREATE TABLE IF NOT EXISTS state(
  key TEXT PRIMARY KEY, val TEXT);
"""


# --------------------------------------------------------------------------
# 错误分类
# --------------------------------------------------------------------------
class EH:
    class Banned(Exception):
        """IP 被临时封禁"""

    class Restricted(Exception):
        """HTTP 451 / 地区限制"""

    class CookieDead(Exception):
        """exhentai 需要登录态"""

    class NeedBackoff(Exception):
        """配额/限速，退避后重试"""


# --------------------------------------------------------------------------
# 抓取层：所有请求经节点池，遇封自动换段重试
# --------------------------------------------------------------------------

class StaticPool:
    """固定本地端口池 + 端口级拉黑

    关键：某个端口的 IP 被封只影响它自己，其他端口继续用；
    只有全部端口都被拉黑时才需要上层冷却。
    """
    DEAD_TTL = 900          # 单个端口拉黑 15 分钟

    def __init__(self, ports, log=print):
        self.ports = [int(x) for x in ports]
        self.i = 0
        self.segments = list(range(len(self.ports)))
        self.log = log
        self.dead = {}          # port -> 解封时间戳
        self.active = self.ports[0]

    def _live(self):
        now = time.time()
        return [p for p in self.ports if self.dead.get(p, 0) <= now]

    @property
    def proxies(self):
        live = self._live()
        if not live:
            live = self.ports          # 全死了也别返回空，让上层去冷却
        port = live[self.i % len(live)]
        self.i = (self.i + 1) % max(1, len(live))
        self.active = port
        pr = f"http://127.0.0.1:{port}"
        return {"http": pr, "https": pr}

    def current(self):
        return {"node": f"static:{self.active}"}

    def mark_dead_current(self):
        """拉黑当前端口，返回剩余可用端口数"""
        self.dead[self.active] = time.time() + self.DEAD_TTL
        left = len(self._live())
        self.log(f"[pool] 拉黑端口 {self.active}（15 分钟），剩余 {left}/{len(self.ports)} 可用")
        return left

    def mark_dead(self, *a, **k):
        self.mark_dead_current()

    def rotate(self, reason=""):
        self.i = (self.i + 1) % max(1, len(self.ports))
        return True

    def switch_to(self, i):
        self.i = i % len(self.ports)
        return True


class Fetcher:
    def __init__(self, pool: ProxyPool, rps=0.7, verbose=True, min_rps=0.15,
                 cooldown=600):
        self.pool = pool
        self.rps = max(rps, min_rps)
        self.min_rps = min_rps
        self.cooldown = cooldown          # 被封后静默多少秒
        self.bans = 0
        self.gap = 1.0 / self.rps
        self.last = 0.0
        self.verbose = verbose
        self.n_req = 0
        self.s = requests.Session()
        self.s.trust_env = False
        self.s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
        self._load_cookies()

    def _load_cookies(self):
        if not os.path.exists(COOKIE_FILE):
            return
        raw = open(COOKIE_FILE, encoding="utf-8").read()
        for k, v in re.findall(r"([\w\-]+)=([^;\s]+)", raw):
            self.s.cookies.set(k, v)
        if self.verbose:
            print(f"[cookie] 已载入 {len(self.s.cookies)} 项")

    def penalize(self):
        """被封：先静默冷却，再把速率砍半（冷却封顶 10 分钟，速率下限 0.3）"""
        self.bans += 1
        old = self.rps
        self.rps = max(0.3, self.rps / 2.0)
        self.gap = 1.0 / self.rps
        cd = min(self.cooldown * self.bans, 600)
        print(f"  [自适应] 第 {self.bans} 次被封：冷却 {cd}s，速率 {old:.2f} → {self.rps:.2f} rps", flush=True)
        time.sleep(cd)

    def _throttle(self):
        d = self.gap - (time.time() - self.last)
        if d > 0:
            time.sleep(d)
        self.last = time.time()

    def get(self, url, tries=None, **kw) -> str:
        tries = tries or (len(self.pool.segments) + 1)
        for i in range(tries):
            self._throttle()
            try:
                r = self.s.get(url, proxies=self.pool.proxies, timeout=30, **kw)
            except requests.RequestException as e:
                if self.verbose:
                    print(f"  [net] {type(e).__name__} retry {i+1}/{tries}")
                time.sleep(2 + i)
                continue

            self.n_req += 1
            body = r.text or ""
            if r.status_code == 451:
                raise EH.Restricted(url)
            if r.status_code == 509:
                time.sleep(20)
                continue
            if BAN_RE.search(body):
                raise EH.Banned(url)
            if EXCESS_RE.search(body) or r.status_code == 429:
                time.sleep(30 * (i + 1))
                continue
            return body
        raise EH.NeedBackoff(url)

    def post_json(self, url, payload, tries=3):
        for i in range(tries):
            self._throttle()
            try:
                r = self.s.post(url, json=payload, proxies=self.pool.proxies, timeout=30)
            except requests.RequestException:
                time.sleep(2 + i)
                continue
            self.n_req += 1
            if r.status_code == 451:
                raise EH.Restricted(url)
            if r.status_code == 509 or EXCESS_RE.search(r.text or ""):
                time.sleep(30 * (i + 1))
                continue
            try:
                return r.json()
            except ValueError:
                time.sleep(3 + i)
        raise EH.NeedBackoff(url)

    # --- 业务动作 -----------------------------------------------------
    def listing(self, query=None, cursor=None):
        """返回 (pairs, next_cursor)。游标式翻页：?next=<gid>"""
        params = {}
        if query:
            params["f_search"] = query
        if cursor:
            params["next"] = cursor
        url = f"{BASE}/?{urlencode(params)}" if params else f"{BASE}/"
        html = self.get(url)
        seen, pairs = set(), []
        for gid, tok in LIST_RE.findall(html):
            if gid not in seen:
                seen.add(gid)
                pairs.append((int(gid), tok))
        if not pairs:
            # 真·没有结果：站方会明确写 No hits found / 没有匹配
            low = html.lower()
            genuine = ('no hits found' in low or 'no results' in low
                       or '没有找到' in html or 'no unfiltered results' in low)
            if not genuine:
                raise EH.NeedBackoff(url)     # 多半是限速/拦截页，不是到底
        m = NEXT_RE.search(html)
        nxt = int(m.group(1)) if m else None
        # 兜底：拿到数据但页面上没有 unext 链接（限速页/结构变体），
        # 用本页最小 gid − 1 当游标，保证一直往前推进而不是误判"到底"
        if nxt is None and pairs:
            nxt = min(g for g, _ in pairs) - 1
        return pairs, nxt

    def gdata(self, pairs):
        if not pairs:
            return []
        res = self.post_json(API, {
            "method": "gdata",
            "gidlist": [[g, t] for g, t in pairs[:25]],
            "namespace": 1,
        })
        return res.get("gmetadata", []) or []

    def detail(self, gid, tok):
        html = self.get(f"{BASE}/g/{gid}/{tok}/")
        fav = FAV_RE.search(html)
        rt = RATE_RE.search(html)
        return (
            int(fav.group(1).replace(",", "")) if fav else None,
            float(rt.group(1)) if rt else None,
        )


# --------------------------------------------------------------------------
# 存储
# --------------------------------------------------------------------------
class Store:
    def __init__(self, path=DB):
        self.c = sqlite3.connect(path, timeout=30)
        try:
            self.c.execute("PRAGMA journal_mode=WAL")
            self.c.execute("PRAGMA busy_timeout=60000")
        except sqlite3.OperationalError:
            pass
        self.c.executescript(DDL)
        self.c.commit()

    def upsert_meta(self, g: dict, ts):
        tags = " | ".join(g.get("tags", []) or [])
        self.c.execute(
            """INSERT INTO gallery(gid,token,title,title_jpn,category,uploader,posted,
                 filecount,rating,torrents,tags,raw)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(gid) DO UPDATE SET
                 token=excluded.token, title=excluded.title, title_jpn=excluded.title_jpn,
                 category=excluded.category, uploader=excluded.uploader,
                 posted=excluded.posted, filecount=excluded.filecount,
                 rating=excluded.rating, torrents=excluded.torrents,
                 tags=excluded.tags, raw=excluded.raw""",
            (
                int(g["gid"]), g.get("token"), g.get("title"), g.get("title_jpn"),
                g.get("category"), g.get("uploader"), int(g.get("posted") or 0),
                int(g.get("filecount") or 0), float(g.get("rating") or 0),
                int(g.get("torrentcount") or 0), tags, str(g)[:4000],
            ),
        )
        self.c.execute(
            "INSERT OR REPLACE INTO snapshot(gid,ts,favs,rating) VALUES(?,?,?,?)",
            (int(g["gid"]), ts, 0, float(g.get("rating") or 0)),
        )

    def set_detail(self, gid, favs, rating, ts):
        self.c.execute(
            "UPDATE gallery SET favs=COALESCE(?,favs), rating=COALESCE(?,rating), detail_ts=? WHERE gid=?",
            (favs, rating, ts, gid),
        )
        if favs is not None:
            self.c.execute(
                "INSERT OR REPLACE INTO snapshot(gid,ts,favs,rating) VALUES(?,?,?,?)",
                (gid, ts, favs, rating or 0),
            )

    def need_detail(self):
        return [r[0] for r in self.c.execute(
            "SELECT gid FROM gallery WHERE detail_ts=0 ORDER BY posted DESC")]

    def get(self, key, default=None):
        r = self.c.execute("SELECT val FROM state WHERE key=?", (key,)).fetchone()
        return r[0] if r else default

    def put(self, key, val):
        self.c.execute("INSERT OR REPLACE INTO state VALUES(?,?)", (key, str(val)))

    def commit(self):
        self.c.commit()

    def rows(self):
        cur = self.c.execute(
            "SELECT gid,title,category,posted,filecount,rating,torrents,favs,tags FROM gallery")
        return cur.fetchall()


# --------------------------------------------------------------------------
# 热度
# --------------------------------------------------------------------------
def bayes(r, votes, C=7.0, m=200):
    return (votes / (votes + m)) * r + (m / (votes + m)) * C


def heat(favs, rating, filecount, torrents=0, posted=0, now=None,
         w=(0.55, 0.20, 0.15, 0.10), half_life=45.0):
    """收藏 0.55 / 评分 0.20 / 页数 0.15 / 种子 0.10，45 天半衰

    - favs 是最强的热度信号，×3 对齐量纲
    - 评分用贝叶斯收缩（票数用 favs 代理，上限 500），避免 3 票 5.0 分虚高
    - 时间衰减：发布当天权重 1.0，45 天后 0.5
    """
    now = now or time.time()
    age = max(0.0, (now - posted) / 86400.0) if posted else 0.0
    votes = min(favs, 500)
    base = (
        w[0] * math.log1p(max(favs, 0) * 3)
        + w[1] * (bayes(rating or 0, votes) / 10.0) * math.log1p(max(favs, 0) + 50)
        + w[2] * math.log1p(max(filecount, 0))
        + w[3] * math.log1p(max(torrents, 0) * 5)
    )
    return base * (1.0 + age / half_life) ** -1.0


def rank(store: Store, top=20):
    now = time.time()
    scored = []
    for gid, title, cat, posted, fc, rt, tr, favs, tags in store.rows():
        s = heat(favs or 0, rt or 0, fc or 0, tr or 0, posted or 0, now)
        scored.append((s, gid, title, cat, favs or 0, rt or 0, fc or 0))
    scored.sort(reverse=True)
    return scored[:top]


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------
def crawl(f: Fetcher, st: Store, pages=1, tags=None, max_detail=20, min_fav=0, key_suffix=""):
    seen = 0
    for tag in (tags or [None]):
        cursor = st.get(f"cursor::{tag}{key_suffix}")
        cursor = int(cursor) if cursor else None
        hops = 0
        misses = 0
        while hops < pages:
            key = f"cursor::{tag}{key_suffix}"
            try:
                pairs, nxt = f.listing(query=tag, cursor=cursor)
            except EH.Restricted:
                print(f"[451] {f.pool.current()['node']} 地区受限，换段")
                f.pool.mark_dead()
                f.pool.rotate("451")
                continue
            except EH.Banned:
                node = f.pool.current()["node"]
                print(f"[BAN] {node} 被 E-H 封", flush=True)
                if hasattr(f.pool, "mark_dead_current"):
                    left = f.pool.mark_dead_current()
                    if left > 0:
                        # 还有其他干净出口 → 不冷却，立刻换口重试
                        f.pool.rotate("ban")
                        continue
                f.pool.mark_dead()
                f.penalize()                 # 全挂才冷却降速
                if not f.pool.rotate("ban"):
                    return seen
                continue
            except EH.NeedBackoff:
                misses += 1
                print(f"[backoff] 疑似限速/空页，第 {misses} 次，冷却 90s 后重试同一游标", flush=True)
                time.sleep(90)
                if misses >= 5:
                    print("[backoff] 连续 5 次，放弃本轮（游标已保存）", flush=True)
                    return seen
                continue

            if not pairs:
                print(f"[end] {tag or 'front'} 已到列表末尾")
                break

            hops += 1
            misses = 0
            self_ok = globals().setdefault("_OK_HOPS", {"n": 0})
            self_ok["n"] += 1
            if self_ok["n"] % 200 == 0 and f.bans > 0:
                f.bans = 0
                f.rps = min(1.0, f.rps * 2)
                f.gap = 1.0 / f.rps
                print(f"  [自适应] 连续 200 跳正常，重置封禁计数，速率回到 {f.rps:.2f} rps", flush=True)
            print(f"[list] {tag or 'front'} hop{hops} cursor={cursor} → {len(pairs)} 条，next={nxt}")
            ts = int(time.time())
            for i in range(0, len(pairs), 25):
                chunk = pairs[i:i + 25]
                try:
                    metas = f.gdata(chunk)
                except EH.NeedBackoff:
                    print("  [backoff] api 限速，60s 后重试本批", flush=True)
                    time.sleep(60)
                    try:
                        metas = f.gdata(chunk)
                    except Exception:
                        continue
                except (EH.Banned, EH.Restricted) as e:
                    print(f"[{type(e).__name__}] api 被封，换段重试本批")
                    f.pool.mark_dead()
                    if not f.pool.rotate("api"):
                        return seen
                    metas = f.gdata(chunk)
                for g in metas:
                    st.upsert_meta(g, ts)
                    seen += 1
            cursor = nxt
            if cursor:
                st.put(key, cursor)
            else:
                st.put(key, "end")
            st.commit()
            if not nxt:
                print("[end] 没有下一页了")
                break

    st.commit()
    # 补 favcount：只对"还没抓过详情"的最新一批
    todo = st.need_detail()[:max_detail]
    done = 0
    for gid in todo:
        row = st.c.execute("SELECT token FROM gallery WHERE gid=?", (gid,)).fetchone()
        if not row:
            continue
        try:
            favs, rt = f.detail(gid, row[0])
        except EH.Banned:
            print(f"[BAN] 详情页被封，换段")
            f.pool.mark_dead()
            if not f.pool.rotate("detail"):
                break
            continue
        except EH.NeedBackoff:
            continue
        st.set_detail(gid, favs, rt, int(time.time()))
        done += 1
        if done % 5 == 0:
            st.commit()
        if done % 50 == 0:
            print(f"  [fav] {done}/{len(todo)} ... 当前节点 {f.pool.current()['node']}", flush=True)
    st.commit()
    print(f"[done] 元数据 {seen} 条，补详情 {done} 条，累计请求 {f.n_req} 次")
    return seen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=1)
    ap.add_argument("--tags", default=None, help="逗号分隔，如 language:chinese")
    ap.add_argument("--rps", type=float, default=0.7)
    ap.add_argument("--max-detail", type=int, default=20)
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--csv", default=None)
    ap.add_argument("--db", default=DB)
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--ctrl", default="http://127.0.0.1:9090")
    ap.add_argument("--pool", default=None, help="节点池 json，默认 nodes_pool.json")
    ap.add_argument("--start-cursor", type=int, default=None, help="从指定 gid 开始翻（分片用）")
    ap.add_argument("--cursor-key", default="", help="游标 state 键后缀，多进程分片时区分")
    ap.add_argument("--static-ports", default=None, help="用固定本地端口列表（逗号分隔），不走节点池")
    ap.add_argument("--anon", action="store_true", help="不加载 cookies.txt（列表用匿名，避免账号多 IP 并发）")
    a = ap.parse_args()

    _LOCK = _single_instance("eh_crawler")
    if a.smoke:
        a.pages, a.max_detail, a.top = 1, 3, 5

    from proxy_pool import POOL_FILE
    if a.static_ports:
        pool = StaticPool([x for x in a.static_ports.split(",") if x.strip()],
                          log=lambda m: print(m, flush=True))
        print(f"[pool] 静态端口池: {pool.ports}", flush=True)
    else:
        pool = ProxyPool(pool_file=a.pool or POOL_FILE, ctrl=a.ctrl)
    if not pool.switch_to(0):
        print("[!] 切换节点失败，检查 Clash API")
        sys.exit(2)

    f = Fetcher(pool, rps=a.rps)
    if a.anon:
        f.s.cookies.clear()
        print("[cookie] 已按 --anon 清空（匿名模式）", flush=True)
    st = Store(a.db)
    tags = [t.strip() for t in a.tags.split(",")] if a.tags else None
    if a.start_cursor:
        st.put(f"cursor::None{a.cursor_key}", a.start_cursor)
        st.commit()
        print(f"[shard] 游标起点 {a.start_cursor}（key 后缀 '{a.cursor_key}'）", flush=True)
    crawl(f, st, pages=a.pages, tags=tags, max_detail=a.max_detail, key_suffix=a.cursor_key)

    print("\n=== 热度 TOP ===")
    print(f"{'#':<3}{'heat':<8}{'favs':<7}{'rate':<6}{'page':<6}gid       title")
    top = rank(st, a.top)
    for i, (s, gid, title, cat, favs, rt, fc) in enumerate(top, 1):
        print(f"{i:<3}{s:<8.2f}{favs:<7}{rt:<6.1f}{fc:<6}{gid:<10}{(title or '')[:56]}")

    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8-sig") as fp:
            w = csv.writer(fp)
            w.writerow(["rank", "heat", "gid", "title", "category", "favs", "rating", "pages"])
            for i, (s, gid, title, cat, favs, rt, fc) in enumerate(top, 1):
                w.writerow([i, round(s, 4), gid, title, cat, favs, rt, fc])
        print(f"\n[+] 已导出 {a.csv}")

    st.commit()
    print(f"\n[pool] {pool.summary()}")


if __name__ == "__main__":
    main()
