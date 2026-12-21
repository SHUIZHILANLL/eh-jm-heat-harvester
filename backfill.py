# -*- coding: utf-8 -*-
"""
favcount 多端口并行回填器（带实时进度）

原理：一个 mihomo 进程开多个 mixed 入站端口，每个端口钉死一个独立 /24 的节点,
      所以 5 个端口 = 5 条互不干扰的出口 IP，可以真并行（切节点是全局状态，端口不用切）。

用法：
    python backfill.py                       # 5 端口并行，默认 2 rps/端口
    python backfill.py --rps 3 --ports 7890,7891
    python backfill.py --watch                # 只看进度，不跑
"""
import argparse
import os
import re
import sqlite3
import sys
import threading
import time

import requests

from eh_crawler import BASE, BAN_RE, DB, EXCESS_RE, FAV_RE, RATE_RE, UA

PORTS = [7890, 7891, 7892, 7893, 7894]
BANS = {"n": 0}
_BAN_LOCK = threading.Lock()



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

def _mark_ban():
    with _BAN_LOCK:
        BANS["n"] += 1
PROG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "progress.txt")


class Counter:
    def __init__(self, total):
        self.total = total
        self.done = 0
        self.fail = 0
        self.per_port = {}
        self.lock = threading.Lock()
        self.t0 = time.time()

    def add(self, port, ok):
        with self.lock:
            if ok:
                self.done += 1
            else:
                self.fail += 1
            self.per_port[port] = self.per_port.get(port, 0) + 1

    def snap(self):
        with self.lock:
            return self.done, self.fail, dict(self.per_port)



COOKIE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cookies.txt")
COOKIES = {}

def load_cookies(path=COOKIE_FILE):
    """cookies.txt 存在就加载；一行分号分隔或 key=value 多行都支持"""
    global COOKIES
    if not os.path.exists(path):
        return 0
    import re as _re
    raw = open(path, encoding="utf-8").read()
    for k, v in _re.findall(r"([A-Za-z0-9_\-]+)=([^;\s]+)", raw):
        if v and not v.startswith("填"):
            COOKIES[k] = v
    return len(COOKIES)


def proxy_of(port):
    p = f"http://127.0.0.1:{port}"
    return {"http": p, "https": p}


def probe(port, timeout=12):
    try:
        r = requests.get("https://ifconfig.me/ip", proxies=proxy_of(port), timeout=timeout)
        return r.text.strip()
    except Exception:
        return None


def pending(db=DB):
    con = sqlite3.connect(db, timeout=60)
    con.execute("PRAGMA busy_timeout=60000")
    try:
        rows = con.execute(
            "SELECT gid, token FROM gallery "
            "WHERE detail_ts=0 AND token IS NOT NULL ORDER BY posted DESC").fetchall()
    finally:
        con.close()
    return rows


def fetch_fav(s, url, pr, max_bytes=262144):
    """流式读取，读到 id="favcount" 立即断开。

    实测 favcount 出现在页面 24% 处（5482/23240 字节），
    整页 3.65s → 早停 1.55s，省 65% 时间和带宽。
    返回 (状态, 收藏数)；状态: ok / banned / restricted / rate / err
    """
    try:
        with s.get(url, proxies=pr, timeout=30, stream=True) as r:
            if r.status_code == 451:
                return "restricted", None
            if r.status_code == 404:
                return "gone", None
            if r.status_code in (429, 509):
                return "rate", None
            buf = b""
            for chunk in r.iter_content(2048):
                buf += chunk
                if b'id="favcount"' in buf:
                    break
                if len(buf) > max_bytes:
                    break
            txt = buf.decode("utf-8", "ignore")
    except Exception:
        return "err", None

    if BAN_RE.search(txt):
        return "banned", None
    if EXCESS_RE.search(txt):
        return "rate", None
    m = FAV_RE.search(txt)
    if m:
        return "ok", int(m.group(1).replace(",", ""))
    # 0/1 等少量收藏在页面上显示为单词：Never=0, Once=1, Twice=2 ...
    mw = re.search(r'id="favcount"[^>]*>\s*([A-Za-z]+)\s*<', txt)
    if mw:
        words = {"never": 0, "once": 1, "twice": 2, "thrice": 3}
        w = mw.group(1).lower()
        if w in words:
            return "ok", words[w]
    return "ok", None


def worker(port, jobs, ctr, rps, tag="", daily=False):
    con = sqlite3.connect(DB, timeout=30)
    try:
        con.execute("PRAGMA busy_timeout=60000")
    except sqlite3.OperationalError:
        pass
    s = requests.Session()
    s.trust_env = False
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    if not COOKIES:
        load_cookies()
    for k, v in COOKIES.items():
        s.cookies.set(k, v)
    gap = 1.0 / rps
    pr = proxy_of(port)

    for gid, tok in jobs:
        t = time.time()
        status, favs = fetch_fav(s, f"{BASE}/g/{gid}/{tok}/?nw=session", pr)

        if status == "restricted":
            print(f"[{port}{tag}] 451 地区受限，worker 退出", flush=True)
            return
        if status == "gone":
            # 404：画廊已删除/不可用 → 标记已处理，不再反复重试
            con.execute("UPDATE gallery SET detail_ts=? WHERE gid=?", (int(time.time()), gid))
            con.commit()
            ctr.add(port, True)
            continue
        if status == "banned":
            _mark_ban()
            print(f"[{port}{tag}] BANNED，worker 退出（本轮累计封禁 {BANS['n']}）", flush=True)
            return
        if status == "rate":
            time.sleep(15)
            ctr.add(port, False)
            continue
        if status == "err":
            ctr.add(port, False)
            time.sleep(1.5)
            continue

        ts = int(time.time())
        if favs is None:
            # 没解析到收藏数（多为封禁/异常页）→ 不标记已尝试，下次还来
            con.execute("UPDATE gallery SET detail_ts=0 WHERE gid=?", (gid,))
        else:
            con.execute("UPDATE gallery SET favs=?, detail_ts=? WHERE gid=?", (favs, ts, gid))
        if favs is not None:
            if daily:
                ds = ts - (ts % 86400)
                con.execute("DELETE FROM snapshot WHERE gid=? AND ts>=? AND ts<?",
                            (gid, ds, ds + 86400))
            con.execute(
                "INSERT OR REPLACE INTO snapshot(gid,ts,favs,rating) VALUES(?,?,?,?)",
                (gid, ts, favs, 0),
            )
        con.commit()
        ctr.add(port, favs is not None)

        d = gap - (time.time() - t)
        if d > 0:
            time.sleep(d)
    con.close()


def monitor(ctr, stop, ports, every=3.0):
    last_done, last_t = 0, time.time()
    while not stop.is_set():
        time.sleep(every)
        done, fail, per = ctr.snap()
        el = time.time() - ctr.t0
        inst = (done - last_done) / max(1e-6, time.time() - last_t)
        last_done, last_t = done, time.time()
        left = ctr.total - done
        eta = left / inst if inst > 0.05 else float("inf")
        bar_n = 24
        filled = int(bar_n * done / max(1, ctr.total))
        bar = "█" * filled + "░" * (bar_n - filled)
        per_s = " ".join(f"{p}:{n}" for p, n in sorted(per.items()))
        line = (
            f"[{bar}] {done}/{ctr.total} ({done*100//max(1,ctr.total)}%)  "
            f"失败{fail}  {inst:.1f}/s  已用{el:.0f}s  剩余~{eta:.0f}s  | {per_s}"
        )
        print(line, flush=True)
        try:
            with open(PROG, "w", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass


def enable_wal(db=DB, tries=10):
    """WAL 必须在起线程之前单线程设置，否则多线程同时 PRAGMA 会 database is locked"""
    for _ in range(tries):
        try:
            con = sqlite3.connect(db, timeout=30)
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA busy_timeout=60000")
            con.close()
            return True
        except sqlite3.OperationalError:
            time.sleep(1)
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ports", default=",".join(map(str, PORTS)))
    ap.add_argument("--rps", type=float, default=2.0, help="每个线程的速率")
    ap.add_argument("--threads", type=int, default=1, help="每个端口的并发线程数（延迟 ~2s，靠并发而不是提速）")
    ap.add_argument("--watch", action="store_true")
    ap.add_argument("--db", default=DB)
    a = ap.parse_args()

    _LOCK = _single_instance("backfill")
    total_all = len(pending(a.db))
    if a.watch:
        while True:
            try:
                print(open(PROG, encoding="utf-8").read().strip() or "还没有进度")
            except OSError:
                print("还没有进度")
            time.sleep(2)
        return

    ports = [int(p) for p in a.ports.split(",") if p.strip()]
    n_ck = load_cookies()
    print(f"[*] 待补 favcount: {total_all} 条   cookie: {n_ck} 个字段" + ("（已登录，配额更高）" if n_ck else "（匿名，容易被限速）"), flush=True)

    live = []
    for p in ports:
        ip = probe(p)
        if ip:
            live.append((p, ip))
            print(f"    port {p}  {ip}", flush=True)
        else:
            print(f"    port {p}  不可用，跳过", flush=True)
    if not live:
        print("[!] 没有可用端口")
        sys.exit(2)

    jobs = pending(a.db)
    print(f"[*] WAL: {'OK' if enable_wal(a.db) else '失败'}", flush=True)
    ctr = Counter(len(jobs))
    print(f"[*] {len(live)} 个通道并行，每通道 {a.rps} rps，"
          f"合计 ~{len(live)*a.rps:.0f} rps → 预计 {len(jobs)/max(1,len(live)*a.rps):.0f}s", flush=True)

    stop = threading.Event()
    mon = threading.Thread(target=monitor, args=(ctr, stop, [p for p, _ in live]), daemon=True)
    mon.start()

    rounds = 0
    while jobs and rounds < 3:
        rounds += 1
        if rounds > 1:
            print(f"\n[round {rounds}] 还有 {len(jobs)} 条待补，用剩余通道再跑一轮", flush=True)
        buckets = {p: [] for p, _ in live}
        for i, item in enumerate(jobs):
            buckets[live[i % len(live)][0]].append(item)
        ctr.total = ctr.done + len(jobs)

        ths = []
        for p, ip in live:
            jobs_p = buckets[p]
            if not jobs_p:
                continue
            for k in range(max(1, a.threads)):
                sub = jobs_p[k::max(1, a.threads)]
                if not sub:
                    continue
                t = threading.Thread(target=worker, args=(p, sub, ctr, a.rps, f"|{ip[-6:]}#{k}"), daemon=True)
                t.start()
                ths.append(t)
        for t in ths:
            t.join()
        jobs = pending(a.db)
        if BANS["n"] >= 2:
            print(f"[!] 本轮 {BANS['n']} 条通道被封，熔断退出（冷却 60 分钟后再来）", flush=True)
            break

    stop.set()
    time.sleep(3.2)

    done, fail, per = ctr.snap()
    print(f"\n[done] 成功 {done} / 失败 {fail} / 共 {ctr.total}，用时 {time.time()-ctr.t0:.0f}s", flush=True)
    con = sqlite3.connect(a.db)
    cov = con.execute("SELECT COUNT(*), SUM(favs>0) FROM gallery").fetchone()
    print(f"[db] 画廊 {cov[0]} 条，其中有收藏数 {cov[1] or 0} 条 "
          f"({(cov[1] or 0)*100//max(1,cov[0])}%)", flush=True)


if __name__ == "__main__":
    main()
