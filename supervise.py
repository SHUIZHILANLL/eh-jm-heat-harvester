# -*- coding: utf-8 -*-
"""
常驻自愈循环：列表 ↔ favcount 交替跑，出错自动重启，直到列表翻完或长期无进展

为什么需要它：
  单次 eh_crawler 跑几十分钟就会因为限速/空页/被封而退出。
  每次都手动重启不现实，所以用一个外层循环把它当"会失败的任务"来跑。

用法：
    python supervise.py                        # 默认：列表 300 页 + favcount，循环到无进展
    python supervise.py --rounds 50            # 最多 50 轮
    python supervise.py --crawl-pages 500 --rps 0.5
"""
import argparse
import os
import subprocess
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "eh.db")
LOG = os.path.join(HERE, "logs", "supervise.log")
POOL = os.path.join(HERE, "nodes_pool_live.json")


def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def counts():
    c = sqlite3.connect(DB, timeout=30)
    t, f = c.execute("SELECT COUNT(*), SUM(favs>0) FROM gallery").fetchone()
    cur = c.execute("SELECT val FROM state WHERE key LIKE 'cursor::%'").fetchone()
    c.close()
    return t, (f or 0), (cur[0] if cur else "-")


def run(cmd, timeout=None, tag="sub"):
    """子进程输出实时落盘，方便 tail 看进度"""
    os.makedirs(os.path.join(HERE, "logs"), exist_ok=True)
    path = os.path.join(HERE, "logs", f"{tag}-{time.strftime('%H%M%S')}.log")
    log("→ " + os.path.basename(str(cmd[1])) + f"  输出: logs/{os.path.basename(path)}")
    with open(path, "w", encoding="utf-8", errors="ignore") as fp:
        p = subprocess.Popen(cmd, cwd=HERE, stdout=fp, stderr=subprocess.STDOUT, text=True)
        try:
            p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            log("   ! 超时，已终止")
            return -9
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            tail = [l.rstrip() for l in f.readlines()[-3:]]
        for l in tail:
            log("   " + l[:150])
    except Exception:
        pass
    return p.returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=100)
    ap.add_argument("--crawl-pages", type=int, default=300)
    ap.add_argument("--rps", type=float, default=0.5)
    ap.add_argument("--ports", default="7892,7894")
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--backfill-rps", type=float, default=1.0)
    ap.add_argument("--idle-limit", type=int, default=3, help="连续 N 轮无增长就停")
    a = ap.parse_args()

    py = sys.executable
    BF = [None]
    idle = 0
    prev = counts()
    log(f"启动  supervise  初始 画廊={prev[0]} 收藏={prev[1]} 游标={prev[2]}")

    for rnd in range(1, a.rounds + 1):
        log(f"===== 第 {rnd} 轮 =====")
        if BF[0] is None or BF[0].poll() is not None:
            BF[0] = subprocess.Popen(
                [py, "-u", os.path.join(HERE, "backfill.py"),
                 "--ports", a.ports, "--threads", str(a.threads),
                 "--rps", str(a.backfill_rps)],
                cwd=HERE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            log(f"   favcount 后台启动 pid={BF[0].pid}")

        run([py, "-u", os.path.join(HERE, "eh_crawler.py"),
             "--pages", str(a.crawl_pages), "--max-detail", "0",
             "--rps", str(a.rps), "--pool", POOL, "--anon", "--top", "1"], timeout=7200, tag="crawl")

        # favcount 常驻后台，与列表并行（不在列表跑完才开工）
        if BF[0] is None or BF[0].poll() is not None:
            BF[0] = subprocess.Popen(
                [py, "-u", os.path.join(HERE, "backfill.py"),
                 "--ports", a.ports, "--threads", str(a.threads),
                 "--rps", str(a.backfill_rps)],
                cwd=HERE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            log(f"   favcount 后台启动 pid={BF[0].pid}")

        now = counts()
        gained = now[0] - prev[0]
        log(f"本轮 +{gained} 画廊 → 总计 {now[0]}，收藏数 {now[1]}，游标 {now[2]}")
        if gained <= 0:
            idle += 1
            log(f"无增长计数 {idle}/{a.idle_limit}")
            if idle >= a.idle_limit:
                log("连续无增长，判定列表已翻完，退出")
                break
        else:
            idle = 0
        prev = now
        time.sleep(10)

    log("supervise 结束")


if __name__ == "__main__":
    main()
