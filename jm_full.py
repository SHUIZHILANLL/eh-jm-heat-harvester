# -*- coding: utf-8 -*-
"""
JM 全量扫描：把每个标签的搜索结果翻到最后一页

之前的 jm_sweep 只翻 10 页（800 条/标签），所以"新增 0"是假饱和。
JM 的 search 接口 total 上限 10000（80 条/页 → 125 页）。

策略：
  - 标签池：jm_tag 里所有出现过的标签（2.6 万个）
  - 每个标签按 order_by=mr 翻页，直到返回空/不足一页
  - total 达到 10000 上限的（最热标签），再用 mv（最多观看）、tf（最多喜欢）
    各翻一遍 —— 排序不同，切片不同，能多捞不少
  - 并发：--threads 个线程，每线程独立 client + 独立 sqlite 连接

用法：
    python jm_full.py --threads 12
    python jm_full.py --threads 12 --orders mr,mv,tf
    python jm_full.py --tags 巨乳,NTR --pages-max 20
"""
import argparse
import math
import os
import sqlite3
import sys
import threading
import time

from jm_crawler import connect, make_client, upsert_basic, _single_instance

DB = "jm.db"
PAGE_SIZE = 80
API_TOTAL_CAP = 10000
PAGES_CAP = 125


class Stat:
    def __init__(self):
        self.lock = threading.Lock()
        self.req = 0
        self.new = 0
        self.pages = 0
        self.dup = 0
        self.err = 0
        self.tags_done = 0

    def add(self, **kw):
        with self.lock:
            for k, v in kw.items():
                setattr(self, k, getattr(self, k) + v)


def worker(name, tasks, stat, stop, orders, pages_max):
    """每线程一个 client、一个连接；thread-local 避免共享"""
    con = connect(DB)
    con.execute("PRAGMA busy_timeout=60000")
    cli = make_client(7890)     # 本地代理，JM 无需换 IP
    while not stop.is_set():
        try:
            tag, order = tasks.pop()
        except IndexError:
            return
        page = 1
        got_new = 0
        while page <= pages_max:
            try:
                pg = cli.search_tag(tag, page=page, order_by=order, time="a", category="0")
            except Exception as e:
                stat.add(err=1)
                print(f"  [{name}] {tag} p{page} {type(e).__name__}: {str(e)[:60]}", flush=True)
                time.sleep(2)
                page += 1
                if page > 3 and got_new == 0:
                    break
                continue
            total = getattr(pg, "total", 0) or 0
            items = list(pg)
            stat.add(req=1, pages=1)
            if order == "mr" and page == 1:
                try:
                    con.execute("INSERT OR REPLACE INTO jm_tag_total(tag,total) VALUES(?,?)",
                                (tag, total))
                    con.commit()
                except Exception:
                    pass
            if not items:
                break
            for it in items:
                aid = int(it[0])
                info = it[1] if isinstance(it[1], dict) else {"name": str(it[1])}
                r = con.execute("SELECT 1 FROM album WHERE album_id=?", (aid,)).fetchone()
                if not r:
                    got_new += 1
                    stat.add(new=1)
                else:
                    stat.add(dup=1)
                upsert_basic(con, aid, info)
            con.commit()
            if len(items) < PAGE_SIZE:
                break
            if total and page * PAGE_SIZE >= total:
                break
            page += 1
            time.sleep(0.25)
        try:
            con.execute("INSERT OR IGNORE INTO jm_done(tag, ord) VALUES(?,?)", (tag, order))
            con.commit()
        except Exception:
            pass
        stat.add(tags_done=1)
        if got_new:
            print(f"  [{name}] {tag}/{order} +{got_new}", flush=True)


def main():
    global _lk
    ap = argparse.ArgumentParser()
    ap.add_argument("--threads", type=int, default=12)
    ap.add_argument("--orders", default="mr,mv,tf")
    ap.add_argument("--tags", default=None)
    ap.add_argument("--pages-max", type=int, default=PAGES_CAP)
    ap.add_argument("--limit-tags", type=int, default=0)
    a = ap.parse_args()
    _lk = _single_instance("jm_full")

    orders = [x.strip() for x in a.orders.split(",") if x.strip()]
    con = connect(DB)
    if a.tags:
        base_tags = [t.strip() for t in a.tags.split(",") if t.strip()]
    else:
        base_tags = [r[0] for r in con.execute(
            "SELECT tag, COUNT(*) n FROM jm_tag GROUP BY tag ORDER BY n DESC")]
    if a.limit_tags:
        base_tags = base_tags[:a.limit_tags]

    con.execute("CREATE TABLE IF NOT EXISTS jm_tag_total(tag TEXT PRIMARY KEY, total INTEGER)")
    con.execute("CREATE TABLE IF NOT EXISTS jm_done(tag TEXT, ord TEXT, PRIMARY KEY(tag, ord))")
    con.commit()
    done_set = {(r[0], r[1]) for r in con.execute("SELECT tag, ord FROM jm_done")}

    def run_phase(tasks, label):
        tasks = list(reversed(tasks))
        stat = Stat()
        stop = threading.Event()
        ths = [threading.Thread(target=worker,
                                args=(f"{label}{i}", tasks, stat, stop, orders, a.pages_max),
                                daemon=True) for i in range(a.threads)]
        for t in ths:
            t.start()
        t0 = time.time()
        try:
            while any(t.is_alive() for t in ths):
                time.sleep(20)
                el = time.time() - t0
                tot = con.execute("SELECT COUNT(*) FROM album").fetchone()[0]
                print(f"[{label} {el:5.0f}s] req={stat.req:,} 新 {stat.new:,} 页 {stat.pages:,} "
                      f"完成 {stat.tags_done:,}/{len(tasks):,} 错 {stat.err} → 库内 {tot:,}",
                      flush=True)
                # 给监控页用的进度文件
                try:
                    import json as _json
                    _json.dump({
                        "phase": label, "ts": int(time.time()), "elapsed_s": int(el),
                        "req": stat.req, "new": stat.new, "pages": stat.pages,
                        "done": stat.tags_done, "total": len(tasks), "err": stat.err,
                        "albums": tot,
                        "rate_new_ps": round(stat.new / el, 1) if el else 0,
                        "rate_req_ps": round(stat.req / el, 1) if el else 0,
                        "threads": a.threads,
                    }, open(os.path.join(os.path.dirname(DB), "logs", "jm_full_status.json"),
                            "w", encoding="utf-8"))
                except Exception:
                    pass
        except KeyboardInterrupt:
            stop.set()
        con.commit()
        return stat

    # 阶段 1：全部标签按 mr 翻到底（跳过已完成）
    tasks1 = [(t, orders[0]) for t in base_tags if (t, orders[0]) not in done_set]
    print(f"[resume] 跳过已完成 {len(base_tags) - len(tasks1):,} 个任务", flush=True)
    s1 = run_phase(tasks1, "P1")

    # 阶段 2：total 触顶（>=9000）的热标签，用其它排序再翻（不同切片）
    if len(orders) > 1:
        hot = [r[0] for r in con.execute(
            "SELECT tag FROM jm_tag_total WHERE total >= 9000 ORDER BY total DESC")]
        tasks2 = [(t, o) for t in hot for o in orders[1:] if (t, o) not in done_set]
        print(f"[P2] 触顶标签 {len(hot)} 个 → 额外任务 {len(tasks2)}", flush=True)
        s2 = run_phase(tasks2, "P2")
        s1.new += s2.new
        s1.req += s2.req
        s1.err += s2.err

    tot = con.execute("SELECT COUNT(*) FROM album").fetchone()[0]
    print(f"[done] 新增 {s1.new:,}，库内 {tot:,}，请求 {s1.req:,}，错误 {s1.err}")


if __name__ == "__main__":
    main()
