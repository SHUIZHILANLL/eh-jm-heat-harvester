# -*- coding: utf-8 -*-
"""
每日快照任务：增量抓新作 → 刷新收藏数 → 写当日快照 → 出增量热度报告

为什么要有它：
  favcount 是累计值，只能看出"谁历史上最受欢迎"。
  每天存一跳，两次快照相减才知道"谁今天在涨" —— 这才是真正的当前热度。

用法：
    python daily.py                        # 标准每日任务（新作 6 页 + 近 45 天作品刷新）
    python daily.py --new-pages 10         # 多抓点新作
    python daily.py --refresh-days 7       # 只刷最近 7 天的作品（快）
    python daily.py --refresh-all          # 全库刷新（慢但最全）
    python daily.py --report-only          # 只出报告，不采集
    python daily.py --limit 300            # 只刷 300 个（调试用）
"""
import argparse
import datetime
import os
import sqlite3
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from backfill import Counter, enable_wal, probe, worker  # noqa: E402
from eh_crawler import DB, Fetcher, Store, crawl  # noqa: E402
from proxy_pool import ProxyPool  # noqa: E402

PORTS = [7890, 7891, 7892, 7893, 7894]
LOG_DIR = os.path.join(HERE, "logs")
REPORT_DIR = os.path.join(HERE, "reports")


def log(msg, fp=None):
    line = f"[{datetime.datetime.now():%H:%M:%S}] {msg}"
    print(line, flush=True)
    if fp:
        fp.write(line + "\n")
        fp.flush()


def refresh_list(con, days=None, limit=None):
    """取需要刷新的 (gid, token)"""
    sql = "SELECT gid, token FROM gallery WHERE token IS NOT NULL"
    args = ()
    if days:
        sql += " AND posted >= ?"
        args = (int(time.time()) - days * 86400,)
    sql += " ORDER BY posted DESC"
    if limit:
        sql += f" LIMIT {int(limit)}"
    return con.execute(sql, args).fetchall()


def do_refresh(pairs, ports, rps, log_fp, ctr=None):
    live = []
    for p in ports:
        ip = probe(p)
        if ip:
            live.append((p, ip))
    if not live:
        log("[!] 没有可用端口", log_fp)
        return 0, 0

    log(f"通道: " + "  ".join(f"{p}→{ip}" for p, ip in live), log_fp)
    enable_wal(DB)
    ctr = ctr or Counter(len(pairs))
    ctr.total = ctr.done + len(pairs)

    buckets = {p: [] for p, _ in live}
    for i, item in enumerate(pairs):
        buckets[live[i % len(live)][0]].append(item)

    ths = []
    for p, ip in live:
        if not buckets[p]:
            continue
        t = threading.Thread(
            target=worker,
            args=(p, buckets[p], ctr, rps, f"|{ip[-6:]}"),
            kwargs={"daily": True},
            daemon=True,
        )
        t.start()
        ths.append(t)
    for t in ths:
        t.join()
    done, fail, _ = ctr.snap()
    return done, fail


def report(con, top=15, min_gap_h=12):
    """对比每个画廊最近两条快照，算每日增量"""
    rows = con.execute(
        """
        WITH s AS (
          SELECT gid, ts, favs,
                 ROW_NUMBER() OVER (PARTITION BY gid ORDER BY ts DESC) rn
          FROM snapshot
        )
        SELECT a.gid, g.title, a.favs AS new_f, b.favs AS old_f,
               a.ts AS new_t, b.ts AS old_t
        FROM s a
        JOIN s b ON a.gid = b.gid AND a.rn = 1 AND b.rn = 2
        JOIN gallery g ON g.gid = a.gid
        WHERE a.ts > b.ts
        """
    ).fetchall()

    movers = []
    for gid, title, nf, of, nt, ot in rows:
        dt_h = (nt - ot) / 3600.0
        if dt_h < min_gap_h:
            continue
        per_day = (nf - of) / (dt_h / 24.0)
        movers.append((per_day, nf - of, gid, title or "", nf, of, dt_h))
    movers.sort(reverse=True)

    print(f"\n{'='*100}")
    print(f"增量热度榜（两次快照间隔 ≥{min_gap_h}h，按每日新增收藏）")
    print(f"{'='*100}")
    if not movers:
        print("  基线不足：每个画廊还只有一次快照。明天跑完第二轮后这里才会有数据。")
        return movers

    print(f"{'#':<3}{'每日+':>8}{'总增':>7}{'收藏':>8}{'间隔h':>6}  gid        标题")
    for i, (pd, d, gid, title, nf, of, dth) in enumerate(movers[:top], 1):
        print(f"{i:<3}{pd:>8.1f}{d:>7}{nf:>8}{dth:>6.0f}  {gid:<10}{title[:46]}")

    # 标签维度的增量
    tag_delta = {}
    for pd, d, gid, title, nf, of, dth in movers:
        for ns, tag in con.execute("SELECT ns, tag FROM gallery_tag WHERE gid=?", (gid,)):
            tag_delta[(ns, tag)] = tag_delta.get((ns, tag), 0) + d
    top_tags = sorted(tag_delta.items(), key=lambda kv: kv[1], reverse=True)[:10]
    if top_tags:
        print(f"\n本轮新增收藏最多的标签：")
        for (ns, tag), d in top_tags:
            zh = con.execute("SELECT zh FROM tag_ns WHERE ns=? AND tag=?", (ns, tag)).fetchone()
            print(f"  +{d:<6} {ns}:{tag:<32}{(zh[0] if zh else '')}")
    return movers


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--new-pages", type=int, default=6, help="增量抓几页新作")
    ap.add_argument("--refresh-days", type=int, default=45, help="刷新最近 N 天发布的作品")
    ap.add_argument("--refresh-all", action="store_true")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--rps", type=float, default=2.0)
    ap.add_argument("--ports", default=",".join(map(str, PORTS)))
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--min-gap-h", type=float, default=12.0)
    ap.add_argument("--top", type=int, default=15)
    a = ap.parse_args()

    os.makedirs(LOG_DIR, exist_ok=True)
    os.makedirs(REPORT_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d")
    log_path = os.path.join(LOG_DIR, f"daily-{stamp}.log")
    lf = open(log_path, "a", encoding="utf-8")

    t0 = time.time()
    log("=" * 70, lf)
    log("每日快照任务开始", lf)

    con = sqlite3.connect(DB)
    con.execute("PRAGMA busy_timeout=15000")

    if not a.report_only:
        # 1) 增量抓新作（游标续传，只抓新出现的）
        pool = ProxyPool(log=lambda m: log(m, lf))
        f = Fetcher(pool, rps=1.2, verbose=False)
        st = Store(DB)
        log(f"增量抓取：{a.new_pages} 页新作", lf)
        crawl(f, st, pages=a.new_pages, max_detail=0)
        total = con.execute("SELECT COUNT(*) FROM gallery").fetchone()[0]
        log(f"库内画廊 {total} 条", lf)

        # 2) 刷新收藏数（写当日快照）
        days = None if a.refresh_all else a.refresh_days
        pairs = refresh_list(con, days, a.limit)
        log(f"刷新收藏数：{len(pairs)} 条"
            f"（{'全库' if days is None else f'最近 {days} 天'}）", lf)
        ports = [int(p) for p in a.ports.split(",") if p.strip()]
        done, fail = do_refresh(pairs, ports, a.rps, lf)
        log(f"刷新完成：成功 {done} 失败 {fail}", lf)
        con.close()
        con = sqlite3.connect(DB)

    # 3) 报告
    snap = con.execute("SELECT COUNT(*), COUNT(DISTINCT gid) FROM snapshot").fetchone()
    log(f"快照总数 {snap[0]}，覆盖 {snap[1]} 个画廊", lf)
    movers = report(con, a.top, a.min_gap_h)

    rep_path = os.path.join(REPORT_DIR, f"daily-{stamp}.txt")
    with open(rep_path, "w", encoding="utf-8") as f:
        f.write(f"每日报告 {datetime.datetime.now():%Y-%m-%d %H:%M}\n")
        f.write(f"库内画廊：{con.execute('SELECT COUNT(*) FROM gallery').fetchone()[0]}\n")
        f.write(f"快照：{snap[0]} 条 / {snap[1]} 个画廊\n\n")
        f.write("每日新增收藏 TOP:\n")
        for i, (pd, d, gid, title, nf, of, dth) in enumerate(movers[:a.top], 1):
            f.write(f"{i}. +{pd:.1f}/天  总增{d}  收藏{nf}  {gid}  {title[:60]}\n")
    log(f"报告已写 {rep_path}", lf)
    log(f"总用时 {time.time()-t0:.0f}s", lf)
    lf.close()


if __name__ == "__main__":
    main()
