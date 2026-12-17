import os
import subprocess
import time

import requests

BASE = os.path.dirname(os.path.abspath(__file__))
EXE = os.path.join(BASE, "eh-mihomo.exe")   # 专用副本，避免与 Clash Verge 抢内核
TARGETS = [("clash_run", "9090"), ("clash_run2", "9091"),
           ("clash_run3", "9092"), ("clash_run4", "9093")]

for name, ctrl in TARGETS:
    run = os.path.join(BASE, name)
    cfg = os.path.join(run, "config.yaml")
    if not os.path.exists(cfg):
        print(f"{name}: 缺配置，跳过")
        continue
    try:
        sec = open(os.path.join(run, "secret.txt"), encoding="utf-8").read().strip()
    except Exception:
        sec = ""

    alive = False
    try:
        requests.get(f"http://127.0.0.1:{ctrl}/version",
                     headers={"Authorization": f"Bearer {sec}"}, timeout=2)
        alive = True
    except Exception:
        pass
    if alive:
        print(f"{name}: 已在运行 (API {ctrl})")
        continue

    subprocess.Popen([EXE, "-d", run, "-f", cfg],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=0x8 | 0x200)
    ok = False
    for _ in range(24):
        time.sleep(0.5)
        try:
            requests.get(f"http://127.0.0.1:{ctrl}/version",
                         headers={"Authorization": f"Bearer {sec}"}, timeout=2)
            ok = True
            break
        except Exception:
            pass
    print(f"{name}: " + ("已启动" if ok else "启动失败"))
