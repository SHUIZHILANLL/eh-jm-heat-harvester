# -*- coding: utf-8 -*-
"""
E-H 缩略图批量补齐（api.php gdata，一次 25 个）

只补热门前 N（默认 6000），并同步写回 union.db 的 work.cover。

用法：python thumb_backfill.py --top 6000 --ports 7905,7906,7909,7898
"""
import argparse
import os
import sqlite3
import time

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
EH = os.path.join(HERE, "eh.db")
UN = os.path.join(HERE, "union.db")
API = "https://api.e-hentai.org/api.php"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=6000)
    ap.add_argument("--ports", default="7905,7906,7909")
    ap.add_argument("--sleep", type=float, default=1.2)
    a = ap.parse_args()

    ports = [int(x) for x in a.ports.split(",")]
    c = sqlite3.connect(EH, timeout=60)
    c.execute("PRAGMA busy_timeout=60000")
    rows = c.execute(
        "SELECT gid,token FROM gallery WHERE (thumb IS NULL OR thumb='') "
        "ORDER BY heat DESC LIMIT ?", (a.top,)).fetchall()
    print(f"待补缩略图 {len(rows):,} 个（热门前 {a.top}）", flush=True)

    s = requests.Session()
    s.trust_env = False
    s.headers.update({"User-Agent": "Mozilla/5.0", "Accept-Language": "en-US,en;q=0.9"})
    done = 0
    pi = 0
    for i in range(0, len(rows), 25):
        chunk = rows[i:i + 25]
        metas = None
        for attempt in range(len(ports)):
            port = ports[(pi + attempt) % len(ports)]
            pr = {"http": f"http://127.0.0.1:{port}", "https": f"http://127.0.0.1:{port}"}
            try:
                r = s.post(API, json={"method": "gdata",
                                      "gidlist": [[g, t] for g, t in chunk],
                                      "namespace": 1}, proxies=pr, timeout=30)
                if not r.text.lstrip().startswith("{"):
                    print(f"  批次 {i//25} 端口 {port} 被封，换口重试", flush=True)
                    time.sleep(2)
                    continue
                metas = (r.json() or {}).get("gmetadata") or []
                pi = pi + attempt + 1
                break
            except Exception as e:
                print(f"  批次 {i//25} 端口 {port} {type(e).__name__}，换口", flush=True)
                time.sleep(2)
        if metas is None:
            print(f"  批次 {i//25} 全部端口不可用，停 15s", flush=True)
            time.sleep(15)
            continue
        upd = [(str(m.get("thumb")), int(m["gid"])) for m in metas if m.get("thumb")]
        if upd:
            c.executemany("UPDATE gallery SET thumb=? WHERE gid=?", upd)
            c.commit()
            done += len(upd)
        if (i // 25) % 20 == 0:
            print(f"  {i + len(chunk)}/{len(rows)}  成功 {done}", flush=True)
        time.sleep(a.sleep)

    c.close()
    print(f"E-H 缩略图补齐 {done}，写入 union.db …", flush=True)

    # 同步到 union.db
    u = sqlite3.connect(UN, timeout=120)
    u.execute("PRAGMA busy_timeout=60000")
    u.execute("CREATE INDEX IF NOT EXISTS idx_w_eh_gid ON work(eh_gid)")
    u.commit()
    c = sqlite3.connect(EH, timeout=60)
    maps = c.execute("SELECT gid, thumb FROM gallery WHERE thumb IS NOT NULL AND thumb!=''").fetchall()
    c.close()
    upd = [(th, g) for g, th in maps]
    for k in range(0, len(upd), 20000):
        u.executemany("UPDATE work SET cover=? WHERE eh_gid=? AND (cover IS NULL OR cover='')",
                      upd[k:k + 20000])
        u.commit()
    n = u.execute("SELECT COUNT(*) FROM work WHERE cover IS NOT NULL AND cover!=''").fetchone()[0]
    u.close()
    print(f"union.db 有封面的作品: {n:,}")


if __name__ == "__main__":
    main()
