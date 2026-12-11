# -*- coding: utf-8 -*-
"""
JMComic 采集器：榜单/分类/标签 → 专辑详情 → SQLite → 热度榜

和 E-H 那套的关系：
  E-H 只有收藏数（favcount），JM 直接给 views + likes + comment_count，
  所以 JM 的热度可以做三维加权，比 E-H 单指标更靠谱。

数据源全部走 jmcomic 的 API 客户端（自动跟随域名变更），不碰图片。

用法：
    python jm_crawler.py --ranking month --pages 3        # 月榜 3 页
    python jm_crawler.py --ranking week --pages 5
    python jm_crawler.py --filter order=mv time=m --pages 5   # 最多观看 / 本月
    python jm_crawler.py --tag 巨乳 --pages 2
    python jm_crawler.py --detail 200                    # 给缺详情的补齐 views/likes
    python jm_crawler.py --top 20                        # 只结算热度
    python jm_crawler.py --ranking month --pages 3 --detail 80 --workers 4
"""
import argparse
import datetime
import math
import os
import sqlite3
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "jm.db")
PORTS = [7890, 7891, 7892, 7893, 7894]


def _single_instance(name):
    """文件锁保证单实例（已有同通道进程则退出）"""
    import os as _os
    _dir = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "logs")
    _os.makedirs(_dir, exist_ok=True)
    _f = open(_os.path.join(_dir, f"{name}.lock"), "a+")
    try:
        import msvcrt
        msvcrt.locking(_f.fileno(), msvcrt.LK_NBLCK, 1)
    except Exception:
        print(f"[single-instance] {name} 已有实例，退出", flush=True)
        raise SystemExit(0)
    return _f


DDL = """
CREATE TABLE IF NOT EXISTS album(
  album_id INTEGER PRIMARY KEY, name TEXT, authors TEXT, tags TEXT,
  works TEXT, actors TEXT, category TEXT, page_count INTEGER,
  views INTEGER, likes INTEGER, comments INTEGER,
  adddate TEXT, update_at INTEGER, pub_date TEXT, series_id INTEGER,
  detail_ts INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS snapshot(
  album_id INTEGER, ts INTEGER, views INTEGER, likes INTEGER,
  PRIMARY KEY(album_id, ts));
CREATE TABLE IF NOT EXISTS jm_tag(
  album_id INTEGER, tag TEXT, PRIMARY KEY(album_id, tag));
CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, val TEXT);
CREATE INDEX IF NOT EXISTS idx_jm_tag ON jm_tag(tag);
"""


def connect(path=DB):
    con = sqlite3.connect(path, timeout=30)
    con.executescript(DDL)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=15000")
    return con


def make_client(port=7890):
    import jmcomic
    op = jmcomic.JmOption.default()
    c = op.new_jm_client()
    try:
        c.postman.meta_data["proxies"] = {
            "http": f"http://127.0.0.1:{port}",
            "https": f"http://127.0.0.1:{port}",
        }
    except Exception:
        pass
    return c


# --------------------------------------------------------------------------
# 存储
# --------------------------------------------------------------------------
def upsert_basic(con, aid, d):
    """榜单/筛选接口给的简要信息（没有 views/likes）"""
    cat = (d.get("category") or {}).get("title") if isinstance(d.get("category"), dict) else ""
    con.execute(
        """INSERT INTO album(album_id,name,authors,category,adddate,update_at)
           VALUES(?,?,?,?,?,?)
           ON CONFLICT(album_id) DO UPDATE SET
             name=excluded.name, authors=excluded.authors,
             category=COALESCE(NULLIF(excluded.category,''),album.category),
             adddate=COALESCE(NULLIF(excluded.adddate,''),album.adddate),
             update_at=MAX(COALESCE(excluded.update_at,0),COALESCE(album.update_at,0))""",
        (int(aid), d.get("name") or "", d.get("author") or "", cat or "",
         str(d.get("adddate") or ""), int(d.get("update_at") or 0)),
    )


def upsert_detail(con, det, daily=True):
    aid = int(det.album_id)
    ts = int(time.time())
    tags = [str(t) for t in (getattr(det, "tags", None) or [])]
    con.execute(
        """INSERT INTO album(album_id,name,authors,tags,works,actors,page_count,
             views,likes,comments,pub_date,series_id,detail_ts)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(album_id) DO UPDATE SET
             name=excluded.name, authors=excluded.authors, tags=excluded.tags,
             works=excluded.works, actors=excluded.actors,
             page_count=excluded.page_count, views=excluded.views,
             likes=excluded.likes, comments=excluded.comments,
             pub_date=excluded.pub_date, series_id=excluded.series_id,
             detail_ts=excluded.detail_ts""",
        (aid, det.name or "", ",".join(getattr(det, "authors", []) or []),
         " | ".join(tags), ",".join(getattr(det, "works", []) or []),
         ",".join(getattr(det, "actors", []) or []),
         int(getattr(det, "page_count", 0) or 0),
         int(getattr(det, "views", 0) or 0), int(getattr(det, "likes", 0) or 0),
         int(getattr(det, "comment_count", 0) or 0),
         str(getattr(det, "pub_date", "") or ""),
         int(getattr(det, "series_id", 0) or 0), ts),
    )
    con.execute("DELETE FROM jm_tag WHERE album_id=?", (aid,))
    con.executemany("INSERT OR IGNORE INTO jm_tag(album_id,tag) VALUES(?,?)",
                    [(aid, t) for t in tags])
    if daily:
        ds = ts - (ts % 86400)
        con.execute("DELETE FROM snapshot WHERE album_id=? AND ts>=? AND ts<?",
                    (aid, ds, ds + 86400))
    con.execute("INSERT OR REPLACE INTO snapshot(album_id,ts,views,likes) VALUES(?,?,?,?)",
                (aid, ts, int(getattr(det, "views", 0) or 0),
                 int(getattr(det, "likes", 0) or 0)))


# --------------------------------------------------------------------------
# 热度
# --------------------------------------------------------------------------
def heat(views, likes, comments, pub_date=None, half_life=90.0):
    """views 0.45 / likes 0.40 / comments 0.15，90 天半衰"""
    base = (0.45 * math.log1p(max(views, 0))
            + 0.40 * math.log1p(max(likes, 0) * 8)
            + 0.15 * math.log1p(max(comments, 0) * 20))
    age = 0.0
    if pub_date:
        try:
            d = datetime.datetime.strptime(str(pub_date)[:10], "%Y-%m-%d")
            age = max(0.0, (datetime.datetime.now() - d).days)
        except Exception:
            age = 0.0
    return base * (1.0 + age / half_life) ** -1.0


def rank(con, top=20, kind="heat"):
    rows = con.execute(
        "SELECT album_id,name,authors,tags,category,page_count,views,likes,comments,pub_date "
        "FROM album WHERE views>0").fetchall()
    out = []
    for r in rows:
        aid, name, authors, tags, cat, pc, v, l, c, pd = r
        if kind == "views":
            s = v or 0
        elif kind == "likes":
            s = l or 0
        elif kind == "comments":
            s = c or 0
        else:
            s = heat(v or 0, l or 0, c or 0, pd)
        out.append((s, aid, name, authors, cat, pc, v, l, c))
    out.sort(reverse=True)
    return out[:top]


# --------------------------------------------------------------------------
# 采集
# --------------------------------------------------------------------------
def collect_ids(con, args):
    """从榜单/筛选/标签拿到 album_id 列表，顺手存简要信息"""
    c = make_client(7890)
    got = 0
    for page in range(1, args.pages + 1):
        try:
            if args.ranking:
                fn = {"day": c.day_ranking, "week": c.week_ranking,
                      "month": c.month_ranking}[args.ranking]
                res = fn(page=page, category=args.category)
            elif args.tag:
                res = c.search_tag(args.tag, page=page, order_by=args.order,
                                   time=args.time, category=args.category)
            else:
                res = c.categories_filter(page=page, time=args.time,
                                          category=args.category, order_by=args.order)
        except Exception as e:
            print(f"  [ids] page {page} 失败 {type(e).__name__}: {e}")
            break
        if not res:
            break
        for item in res:
            # 注意：JmSearchPage 的 __iter__ 给 (id, name字符串)，
            # 而 res[i] 给 (id, 详情dict) —— 两种都要吃
            if isinstance(item, (tuple, list)) and len(item) >= 2:
                aid = item[0]
                info = item[1] if isinstance(item[1], dict) else {"name": str(item[1])}
            elif isinstance(item, dict):
                aid, info = item.get("id"), item
            else:
                continue
            if not aid:
                continue
            upsert_basic(con, aid, info)
            got += 1
        con.commit()
        print(f"  [ids] {args.ranking or args.tag or 'filter'} p{page} → {len(res)} 条（累计 {got}）")
    return got


def run_details(con, limit, workers, rps, daily=True, ports=None):
    todo = con.execute(
        "SELECT album_id FROM album WHERE detail_ts=0 OR views IS NULL "
        "ORDER BY update_at DESC LIMIT ?", (limit,)).fetchall()
    ids = [r[0] for r in todo]
    if not ids:
        print("[detail] 没有缺详情的专辑")
        return 0

    print(f"[detail] 待补 {len(ids)} 条，{workers} 通道")
    lock = threading.Lock()
    done = [0, 0]  # ok, fail
    t0 = time.time()

    def bg(batch, port, wid):
        try:
            c = make_client(port)
        except Exception as e:
            print(f"  w{wid} 客户端失败 {e}")
            return
        local = sqlite3.connect(DB, timeout=30)
        local.execute("PRAGMA busy_timeout=15000")
        for aid in batch:
            t = time.time()
            try:
                det = c.get_album_detail(aid)
                upsert_detail(local, det, daily=daily)
                local.commit()
                with lock:
                    done[0] += 1
            except Exception as e:
                with lock:
                    done[1] += 1
                if "retry" in str(e).lower() or "429" in str(e):
                    time.sleep(5)
            d = 1.0 / rps - (time.time() - t)
            if d > 0:
                time.sleep(d)
        local.close()

    chunks = [ids[i::workers] for i in range(workers)]
    ths = []
    for w, batch in enumerate(chunks):
        pool = ports or PORTS
        port = pool[w % len(pool)]
        t = threading.Thread(target=bg, args=(batch, port, w), daemon=True)
        t.start()
        ths.append(t)
    for t in ths:
        t.join()
    print(f"[detail] 完成 成功 {done[0]} 失败 {done[1]} 用时 {time.time()-t0:.0f}s")
    return done[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ranking", choices=["day", "week", "month"], default=None)
    ap.add_argument("--tag", default=None)
    ap.add_argument("--filter", action="store_true", help="用分类筛选（配合 --order/--time）")
    ap.add_argument("--order", default="mv", help="mr最新 mv最多观看 mp最多图片 tf最多点赞")
    ap.add_argument("--time", default="m", help="a全部 t今日 w本周 m本月")
    ap.add_argument("--category", default="0")
    ap.add_argument("--pages", type=int, default=1)
    ap.add_argument("--detail", type=int, default=0, help="补多少条详情")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--ports", default="7890,7892,7893,7894,7896,7898", help="工作端口，逗号分隔")
    ap.add_argument("--rps", type=float, default=2.0, help="每通道速率")
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--kind", default="heat", choices=["heat", "views", "likes", "comments"])
    ap.add_argument("--db", default=DB)
    ap.add_argument("--no-collect", action="store_true")
    a = ap.parse_args()

    _LOCK = _single_instance("jm_detail")
    con = connect(a.db)

    if not a.no_collect and (a.ranking or a.tag or a.filter):
        print(f"[ids] ranking={a.ranking} tag={a.tag} order={a.order} time={a.time}")
        collect_ids(con, a)

    if a.detail:
        run_details(con, a.detail, a.workers, a.rps, ports=[int(x) for x in a.ports.split(",") if x.strip()])

    total = con.execute("SELECT COUNT(*), SUM(views>0) FROM album").fetchone()
    print(f"\n库内专辑 {total[0]} 条，其中有浏览量 {total[1] or 0} 条")

    rows = rank(con, a.top, a.kind)
    print(f"\n=== 热度 TOP {len(rows)}（{a.kind}）===")
    print(f"{'#':<3}{'热度':>9}{'浏览':>12}{'点赞':>10}{'评论':>8}{'页数':>6}  标题")
    for i, (s, aid, name, authors, cat, pc, v, l, c) in enumerate(rows, 1):
        print(f"{i:<3}{s:>9.2f}{v or 0:>12}{(l or 0):>10}{(c or 0):>8}{pc or 0:>6}  {(name or '')[:44]}")

    # 标签热度
    tag_rows = con.execute(
        """SELECT t.tag, COUNT(*) n, SUM(a.views) v, SUM(a.likes) l
           FROM jm_tag t JOIN album a ON a.album_id=t.album_id
           GROUP BY t.tag ORDER BY SUM(a.likes) DESC LIMIT 12""").fetchall()
    if tag_rows:
        print(f"\n=== 标签热度（按点赞合计）===")
        for tag, n, v, l in tag_rows:
            print(f"  {tag[:24]:<26} 专辑{n:>4}  浏览{(v or 0):>12}  赞{(l or 0):>10}")


if __name__ == "__main__":
    main()
