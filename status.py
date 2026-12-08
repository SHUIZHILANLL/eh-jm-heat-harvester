# -*- coding: utf-8 -*-
"""一行命令看全部状态：python status.py"""
import os
import re
import sqlite3
import time

HERE = os.path.dirname(os.path.abspath(__file__))
EH = os.path.join(HERE, "eh.db")
JM = os.path.join(HERE, "jm.db")


def eh_stats():
    c = sqlite3.connect(EH, timeout=30)
    t, f = c.execute("SELECT COUNT(*), SUM(favs>0) FROM gallery").fetchone()
    cur = c.execute("SELECT val FROM state WHERE key LIKE 'cursor::%'").fetchone()
    snap = c.execute("SELECT COUNT(*) FROM snapshot").fetchone()[0]
    tags = c.execute("SELECT COUNT(*) FROM gallery_tag").fetchone()[0]
    c.close()
    return t, (f or 0), (cur[0] if cur else "-"), snap, tags


def jm_stats():
    if not os.path.exists(JM):
        return 0, 0
    c = sqlite3.connect(JM, timeout=30)
    t, f = c.execute("SELECT COUNT(*), SUM(views>0) FROM album").fetchone()
    c.close()
    return t, (f or 0)


def ban_status(ports=(7890, 7892, 7893, 7894, 7896, 7898)):
    import requests
    pat = re.compile(r"temporarily banned|excessive|banned due to", re.I)
    out = []
    for p in ports:
        pr = {"http": f"http://127.0.0.1:{p}", "https": f"http://127.0.0.1:{p}"}
        try:
            r = requests.get("https://e-hentai.org/", proxies=pr, timeout=12,
                             headers={"User-Agent": "Mozilla/5.0"})
            ok = r.status_code == 200 and len(r.text) > 3000 and not pat.search(r.text)
            out.append((p, "可用" if ok else "封禁/异常"))
        except Exception:
            out.append((p, "连接失败"))
    return out


def tail_supervise(n=4):
    p = os.path.join(HERE, "logs", "supervise.log")
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8", errors="ignore") as f:
        return [l.rstrip() for l in f.readlines()[-n:]]


def main():
    print(f"时间 {time.strftime('%Y-%m-%d %H:%M:%S')}")
    t, f, cur, snap, tags = eh_stats()
    print(f"\nE-H   画廊 {t:,}   收藏数 {f:,} ({f*100//max(1,t)}%)   快照 {snap:,}   标签关联 {tags:,}")
    print(f"      当前游标 {cur}")
    jt, jf = jm_stats()
    print(f"JM    专辑 {jt:,}   有浏览数 {jf:,}")

    # 5 秒采样算速率
    a = time.time()
    t1, f1, *_ = eh_stats()
    time.sleep(5)
    t2, f2, *_ = eh_stats()
    dt = time.time() - a
    print(f"\n速率  列表 +{(t2-t1)/dt:.1f}/s   favcount +{(f2-f1)/dt:.1f}/s")

    if t2 < t:
        pass
    left_list = max(0, 500000 - t2)
    print(f"      距 50 万：剩 {left_list:,} 条 ≈ {left_list/max(0.1,(t2-t1)/dt)/3600:.1f} 小时（按当前列表速率）")

    print("\n出口状态")
    for p, st in ban_status():
        print(f"      {p}  {st}")

    lines = tail_supervise()
    if lines:
        print("\nsupervise 最近日志")
        for l in lines:
            print("      " + l[:150])


if __name__ == "__main__":
    main()
