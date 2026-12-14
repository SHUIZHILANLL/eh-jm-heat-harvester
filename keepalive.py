# -*- coding: utf-8 -*-
"""
保活脚本（无窗口版，由计划任务用 pythonw.exe 调用）

pythonw.exe 不像 powershell 那样创建控制台窗口，所以不会闪。

检查三件事：
  1. 8770 端口 → 仪表盘
  2. monitor.json 心跳（超过 180 秒没更新）→ 监控
  3. 代理实例 API 存活不足 → start_instances.py

用法（计划任务里）：
  pythonw.exe <path>\\keepalive.py
"""
import json
import os
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "logs", "keepalive.log")
PYW = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
if not os.path.exists(PYW):
    PYW = sys.executable

os.makedirs(os.path.join(HERE, "logs"), exist_ok=True)


def log(msg):
    line = f"{time.strftime('%m-%d %H:%M:%S')} {msg}\n"
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass


def port_open(port, host="127.0.0.1", timeout=1.5):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


def spawn(args, out_name):
    """静默启动（无窗口）"""
    out = open(os.path.join(HERE, "logs", out_name), "a", encoding="utf-8", errors="ignore")
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200   # DETACHED | NEW_GROUP
    return subprocess.Popen([PYW] + args, cwd=HERE,
                            stdout=out, stderr=subprocess.STDOUT, **kw)


def main():
    # 1) 仪表盘
    if not port_open(8770):
        spawn([os.path.join(HERE, "dashboard.py"), "--port", "8770"], "dashboard.out.log")
        log("拉起 dashboard")

    # 1b) 统一统计库服务（8780）
    if not port_open(8780):
        spawn([os.path.join(HERE, "union_server.py"), "--port", "8780"], "union_server.out.log")
        log("拉起 union_server")

    # 2) 监控：优先用 pid 文件判断，pid 不在才拉起
    pid_path = os.path.join(HERE, "logs", "monitor.pid")
    alive = False
    if os.path.exists(pid_path):
        try:
            pid = int(open(pid_path, encoding="utf-8").read().strip())
            os.kill(pid, 0)          # 不发送信号，只探测
            alive = True
        except Exception:
            alive = False
    mon_json = os.path.join(HERE, "monitor.json")
    stale = True
    if os.path.exists(mon_json):
        stale = (time.time() - os.path.getmtime(mon_json)) > 180
    if (not alive) or stale:
        spawn([os.path.join(HERE, "monitor.py"), "--interval", "30", "--stats-every", "10"],
              "monitor.out.log")
        log("拉起 monitor")

    # 3) 代理实例
    alive = sum(1 for p in (9090, 9091, 9092, 9093) if port_open(p))
    if alive < 2:
        subprocess.run([sys.executable, os.path.join(HERE, "start_instances.py")],
                       cwd=HERE, capture_output=True, timeout=180)
        log(f"拉起代理实例（可用 API {alive}）")


if __name__ == "__main__":
    main()
