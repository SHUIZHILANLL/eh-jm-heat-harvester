# -*- coding: utf-8 -*-
"""
补缩略图：用 api.php 批量拿真实 thumb（一次 25 个），只补热度榜靠前的条目

为什么需要：列表接口返回的 thumb 在早期抓取时被截断了，靠猜 URL 拼不出来。

用法：
    python fetch_thumbs.py                # 补 top 1200
    python fetch_thumbs.py --top 3000
"""
import argparse
import os
import re
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from backfill import load_cookies, proxy_of   # noqa: E402

EH = os.path.join(HERE, "eh.db")
API = "https://api.e-hentai.org/api.php"


def ensure_col(con):
    cols = [r[1] for r in con.execute("PRAGMA table_info(gallery)")]
    if "thumb" not in cols:
        con.execute("ALTER TABLE gallery ADD COLUMN thumb TEXT")
        con.commit()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=1200)
    ap.add_argument("--port", type=int, default=7909)
    ap.add_argument("--batch", type=int, default=25)
    a = ap.parse_args()

    import requests
    con = sqlite3.connect(EH, timeout=30)
    ensure_col(con)
    rows = con.execute(
        "SELECT gid, token FROM gallery WHERE (thumb IS NULL OR thumb='') "
        "ORDER BY heat DESC LIMIT ?", (a.top,)).fetchall()
    if not rows:
        print("没有需要补缩略图的行")
        return
    print(f"待补 {len(rows):,} 个缩略图，每批 {a.batch} 个")

    s = requests.Session()
    s.trust_env = False
    s.headers.update({"User-Agent": "Mozilla/5.0", "Accept-Language": "en-US,en;q=0.9"})
    if load_cookies():
        from backfill import COOKIES
        for k, v in COOKIES.items():
            s.cookies.set(k, v)

    pr = proxy_of(a.port)
    done = 0
    for i in range(0, len(rows), a.batch):
        chunk = rows[i:i + a.batch]
        try:
            r = s.post(API, json={"method": "gdata",
                                  "gidlist": [[g, t] for g, t in chunk],
                                  "namespace": 1}, proxies=pr, timeout=30)
            metas = (r.json() or {}).get("gmetadata", []) or []
        except Exception as e:
            print(f"  批次失败 {type(e).__name__}，暂停 5s")
            time.sleep(5)
            continue
        upd = []
        for m in metas:
            th = m.get("thumb") or ""
            if th:
                upd.append((th, int(m["gid"])))
        if upd:
            con.executemany("UPDATE gallery SET thumb=? WHERE gid=?", upd)
            con.commit()
            done += len(upd)
        if (i // a.batch) % 10 == 0:
            print(f"  {i+len(chunk)}/{len(rows)}  已写入 {done}", flush=True)
        time.sleep(1.0)

    left = con.execute("SELECT COUNT(*) FROM gallery WHERE thumb IS NULL OR thumb=''").fetchone()[0]
    print(f"完成：写入 {done}，剩余无缩略图 {left:,}")


if __name__ == "__main__":
    main()
