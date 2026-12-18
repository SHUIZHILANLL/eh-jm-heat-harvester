# -*- coding: utf-8 -*-
"""
常驻监控：采样 → 判断 → 自动修复（lanes + 代理实例）

它自己管理三条采集通道（列表 / favcount / JM），所以不要再手动起同样的进程。

检测项：
  · 各库总量、游标推进（判断"卡住"而不是只看绝对值）
  · 每条通道的进程是否存活
  · 游标 N 分钟不动 → 判定卡死，杀掉重启
  · 代理实例 API 是否可达，不可达则拉起
  · 端口封禁状态（低频探测，避免自己把配额耗掉）

输出：
  monitor.json        给仪表盘用（最近 240 个采样点 + 事件）
  logs/monitor.log    事件流

用法：
    python monitor.py                 # 常驻，30 秒一轮
    python monitor.py --interval 60
    python monitor.py --once           # 只采样一次（调试）
"""
import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from collections import deque

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

EH_DB = os.path.join(HERE, "eh.db")
JM_DB = os.path.join(HERE, "jm.db")
OUT = os.path.join(HERE, "monitor.json")
LOG = os.path.join(HERE, "logs", "monitor.log")

PY = sys.executable

# 0x08000000 = CREATE_NO_WINDOW：从无控制台的 pythonw 里起子进程时，
# 不带它 Windows 会给每个控制台程序新建一个可见的 conhost 窗口（屏幕上一闪）。
NOWIN = 0x08000000 if os.name == "nt" else 0

# 三条通道的命令（monitor 负责它们的生死）
LANES = {
    "eh_list": {
        "cmd": [PY, "-u", "eh_crawler.py", "--pages", "20000", "--max-detail", "0",
                "--rps", "0.6", "--anon",
                "--static-ports", "7894,7898,7906,7908,7910,7911", "--top", "1"],
        "log": "logs/lane-list.log",
        "desc": "E-H 列表（游标翻页）",
    },
    "eh_fav": {
        "cmd": [PY, "-u", "backfill.py",
                "--ports", "7894,7898,7906,7908,7910,7911",
                "--threads", "3", "--rps", "1.5"],
        "log": "logs/lane-fav.log",
        "desc": "E-H 收藏数（favcount）",
    },
    "jm": {
        "cmd": [PY, "-u", "jm_crawler.py", "--detail", "300000",
                "--workers", "24", "--rps", "8"],
        "log": "logs/lane-jm.log",
        "desc": "JM 专辑详情回填（views/likes/comments）",
    },
}

STALL_MINUTES = 20          # 游标多久不动判定卡死
START_COOLDOWN = 300         # 同一通道两次重启的最小间隔（秒）
PROBE_PORTS = [7892, 7893, 7894, 7898, 7903, 7905,
               7906, 7908, 7909, 7910, 7911, 7912]


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def log(msg, level="info"):
    line = f"[{now()}] [{level}] {msg}"
    print(line, flush=True)
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def db_stats():
    out = {}
    try:
        c = sqlite3.connect(EH_DB, timeout=10)
        out["eh_total"] = c.execute("SELECT COUNT(*) FROM gallery").fetchone()[0]
        out["eh_favs"] = c.execute("SELECT SUM(favs>0) FROM gallery").fetchone()[0] or 0
        r = c.execute("SELECT val FROM state WHERE key='cursor::None'").fetchone()
        out["eh_cursor"] = int(r[0]) if r and str(r[0]).isdigit() else None
        out["eh_pending"] = c.execute(
            "SELECT COUNT(*) FROM gallery WHERE detail_ts=0").fetchone()[0]
        c.close()
    except Exception as e:
        out["eh_error"] = str(e)[:80]
    try:
        j = sqlite3.connect(JM_DB, timeout=10)
        out["jm_total"] = j.execute("SELECT COUNT(*) FROM album").fetchone()[0]
        out["jm_detail"] = j.execute("SELECT COUNT(*) FROM album WHERE views>0").fetchone()[0]
        j.close()
    except Exception as e:
        out["jm_error"] = str(e)[:80]
    return out


def instance_ok():
    """检查三个 mihomo 实例的 API"""
    import requests
    checks = [("http://127.0.0.1:9090", None),
              ("http://127.0.0.1:9091", "backfill2"),
              ("http://127.0.0.1:9092", None)]
    ok = {}
    for url, sec in checks:
        try:
            if sec is None:
                p = os.path.join(HERE, "clash_run" if "9090" in url else "clash_run3", "secret.txt")
                sec = open(p, encoding="utf-8").read().strip() if os.path.exists(p) else ""
            requests.get(url + "/version", headers={"Authorization": f"Bearer {sec}"},
                         timeout=3).raise_for_status()
            ok[url.split(":")[2]] = True
        except Exception:
            ok[url.split(":")[2]] = False
    return ok


def probe_ports():
    """低频端口探测：一次请求判断封禁，不消耗配额"""
    import requests
    pat = re.compile(r"banned due to|temporarily banned|excessive request rate", re.I)
    out = {}
    for p in PROBE_PORTS:
        pr = {"http": f"http://127.0.0.1:{p}", "https": f"http://127.0.0.1:{p}"}
        try:
            r = requests.get("https://e-hentai.org/", proxies=pr, timeout=8,
                             headers={"User-Agent": "Mozilla/5.0"})
            if pat.search(r.text):
                out[p] = "banned"
            elif r.status_code == 200 and len(r.text) > 3000:
                out[p] = "ok"
            else:
                out[p] = f"http{r.status_code}"
        except Exception:
            out[p] = "fail"
    return out



PID_DIR = os.path.join(HERE, "logs")


def pidfile(name):
    os.makedirs(PID_DIR, exist_ok=True)
    return os.path.join(PID_DIR, f"lane-{name}.pid")


def read_pid(name):
    try:
        with open(pidfile(name), encoding="utf-8") as f:
            return int(f.read().strip())
    except Exception:
        return None


def write_pid(name, pid):
    try:
        with open(pidfile(name), "w", encoding="utf-8") as f:
            f.write(str(pid))
    except Exception:
        pass


def kill_pid(pid, why=""):
    """按 pid 精确杀进程（不依赖 wmic/powershell）"""
    if not pid:
        return False
    try:
        os.kill(pid, 9)
        log(f"杀掉 {why} pid={pid}", "warn")
        return True
    except Exception:
        return False


LANE_KEYWORDS = ('eh_crawler.py', 'backfill.py', 'jm_sweep.py')


def kill_strays(own_pids):
    """杀掉不属于本监控的采集进程（用 PowerShell 枚举，wmic 已废弃）"""
    killed = []
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
          "Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                             capture_output=True, text=True, timeout=30,
                             creationflags=NOWIN).stdout.strip()
        if not out:
            return killed
        data = json.loads(out)
        if isinstance(data, dict):
            data = [data]
        for item in data:
            pid = int(item.get("ProcessId") or 0)
            cmd = item.get("CommandLine") or ""
            if pid in own_pids or pid == os.getpid():
                continue
            if any(k in cmd for k in LANE_KEYWORDS):
                try:
                    os.kill(pid, 9)
                    killed.append(pid)
                except Exception:
                    pass
    except Exception:
        pass
    return killed


def kill_by_keyword(keyword, keep_pids=()):
    """按脚本名杀掉同通道的孤儿进程（启动前调用，避免同一通道多实例抢锁）"""
    killed = []
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
          "Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                             capture_output=True, text=True, timeout=30,
                             creationflags=NOWIN).stdout.strip()
        if not out:
            return killed
        data = json.loads(out)
        if isinstance(data, dict):
            data = [data]
        for item in data:
            pid = int(item.get("ProcessId") or 0)
            cmd = item.get("CommandLine") or ""
            if pid in keep_pids or pid == os.getpid():
                continue
            if keyword in cmd:
                try:
                    os.kill(pid, 9)
                    killed.append(pid)
                except Exception:
                    pass
    except Exception:
        pass
    return killed


def lock_held(name):
    """若无法取得 <name>.lock 的独占锁，说明已有同通道进程在跑"""
    path = os.path.join(HERE, "logs", f"{name}.lock")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        f = open(path, "a+")
        import msvcrt
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        f.close()
        return False          # 能拿到锁 → 没有别的实例
    except Exception:
        return True           # 拿不到 → 有实例在跑


def ensure_dashboard(port=8770):
    """仪表盘挂了就拉起（它不属于采集通道，单独看）"""
    import socket
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            return True
    except Exception:
        pass
    try:
        subprocess.Popen([PY, "-u", os.path.join(HERE, "dashboard.py"), "--port", str(port)],
                         cwd=HERE,
                         stdout=open(os.path.join(HERE, "logs", "dashboard.out.log"), "a"),
                         stderr=subprocess.STDOUT,
                         creationflags=0x8 | 0x200 if os.name == "nt" else 0)
        log(f"仪表盘未响应 → 已拉起（:{-1 * -port}）", "warn")
        return False
    except Exception as e:
        log(f"拉起仪表盘失败: {e}", "error")
        return False


class Lanes:
    def __init__(self):
        self.procs = {}
        self.last_start = {}
        self.restarts = {k: 0 for k in LANES}

    def alive(self, name):
        p = self.procs.get(name)
        if p is not None and p.poll() is None:
            return True
        # 自己的子进程没了，但锁还被占着 → 有外部实例在跑（别重复启动）
        if lock_held({"eh_list": "eh_crawler", "eh_fav": "backfill",
                      "jm": "jm_detail"}[name]):
            self.external = getattr(self, "external", set())
            self.external.add(name)
            return True
        return False

    def start(self, name, force=False):
        if self.alive(name) and not force:
            return False
        if force and self.alive(name):
            self.procs[name].kill()
            time.sleep(1)
        if time.time() - self.last_start.get(name, 0) < START_COOLDOWN and not force:
            return False
        # 启动前按 pidfile 清掉上一个实例（避免同通道多实例抢 SQLite 锁）
        old_pid = read_pid(name)
        cur = self.procs.get(name)
        if old_pid and (cur is None or cur.pid != old_pid):
            kill_pid(old_pid, f"{name} 旧实例")
        spec = LANES[name]
        os.makedirs(os.path.join(HERE, "logs"), exist_ok=True)
        fp = open(os.path.join(HERE, spec["log"]), "a", encoding="utf-8", errors="ignore")
        fp.write(f"\n===== 启动 {now()} =====\n")
        fp.flush()
        self.procs[name] = subprocess.Popen(
            spec["cmd"], cwd=HERE, stdout=fp, stderr=subprocess.STDOUT,
            creationflags=0x00000008 if os.name == "nt" else 0)
        self.last_start[name] = time.time()
        self.restarts[name] += 1
        write_pid(name, self.procs[name].pid)
        log(f"启动通道 {name}（{spec['desc']}）pid={self.procs[name].pid}")
        return True


def write_state(state):
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--interval", type=int, default=30)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--tag-rebuild-every", type=int, default=240,
                    help="每 N 轮重建一次标签明细表（240 轮≈2 小时）")
    ap.add_argument("--stats-every", type=int, default=20,
                    help="每 N 轮重建一次统计库（一轮 30 秒，20 轮≈10 分钟）")
    a = ap.parse_args()

    # 单实例锁：keepalive 可能重复拉起，第二个进程直接退出
    try:
        import msvcrt
        _lk = open(os.path.join(HERE, "logs", "monitor.lock"), "a+")
        msvcrt.locking(_lk.fileno(), msvcrt.LK_NBLCK, 1)
    except Exception:
        print("已有 monitor 实例在运行，退出", flush=True)
        return

    lanes = Lanes()
    hist = deque(maxlen=240)
    events = deque(maxlen=60)
    last_probe = 0
    ports = {}
    last_cursor = {}
    cursor_stall_since = {}

    def ev(msg, level="info"):
        log(msg, level)
        events.append({"t": now(), "level": level, "msg": msg})

    pid_path = os.path.join(HERE, "logs", "monitor.pid")
    os.makedirs(os.path.dirname(pid_path), exist_ok=True)
    with open(pid_path, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))

    ev("监控启动", "info")
    for nm in LANES:
        old = read_pid(nm)
        if old:
            kill_pid(old, f"历史 {nm}")
    time.sleep(1)
    # 先接管：把已有同名进程留着（如果是我们上次启的子进程则不复用，直接检查）
    for name in LANES:
        if not lanes.alive(name):
            lanes.start(name, force=True)

    rounds = 0
    while True:
        rounds += 1
        s = db_stats()
        inst = instance_ok()

        # 仪表盘保活
        if rounds % 4 == 1:
            ensure_dashboard()

        # 实例挂了就拉起（四个实例一起管，不只是 9090）
        if not all(inst.values()):
            down = [p for p, ok in inst.items() if not ok]
            ev(f"实例不可达 {down} → 拉起", "warn")
            try:
                subprocess.run([PY, os.path.join(HERE, "start_instances.py")],
                               cwd=HERE, capture_output=True, timeout=120,
                               creationflags=NOWIN)
            except Exception as e:
                ev(f"拉起实例失败: {e}", "error")

        if rounds % 20 == 0:
            own = {p.pid for p in lanes.procs.values() if p}
            st = kill_strays(own)
            if st:
                ev(f"清理重复进程: {st}", "warn")

        # 端口封禁状态（每 10 分钟探测一次）
        if time.time() - last_probe > 600:
            ports = probe_ports()
            last_probe = time.time()
            bad = [p for p, v in ports.items() if v != "ok"]
            if bad:
                ev(f"端口异常 {len(bad)} 个: {bad[:6]}", "warn")

        # 通道存活 + 卡死检测
        lane_state = {}
        for name in LANES:
            pause_flag = os.path.join(HERE, "logs", f"pause-{name}")
            if os.path.exists(pause_flag):
                try:
                    until = float(open(pause_flag, encoding="utf-8").read().strip() or 0)
                except Exception:
                    until = 0
                if until and time.time() < until:
                    left = int(until - time.time())
                    lane_state[name] = {"alive": False, "paused": True, "pause_left_s": left,
                                        "restarts": lanes.restarts[name], "desc": LANES[name]["desc"]}
                    if lanes.alive(name):
                        p = lanes.procs.get(name)
                        if p is not None:
                            p.kill()
                        log(f"通道 {name} 已按暂停标记停止，{left//60} 分钟后恢复", "warn")
                    continue
                else:
                    try:
                        os.remove(pause_flag)
                        log(f"通道 {name} 暂停到期，恢复", "info")
                    except OSError:
                        pass
            alive = lanes.alive(name)
            ext = name in getattr(lanes, "external", set())
            stall_s = 0
            if name == "eh_list" and "eh" in cursor_stall_since:
                stall_s = int(time.time() - cursor_stall_since["eh"])
            lane_state[name] = {"alive": alive, "restarts": lanes.restarts[name],
                                "external": ext, "stall_s": stall_s,
                                "desc": LANES[name]["desc"]}
            if not alive:
                if lanes.start(name):
                    ev(f"通道 {name} 已退出 → 已重启", "warn")

        # 列表卡死：游标 N 分钟不变
        cur = s.get("eh_cursor")
        if cur is not None:
            if last_cursor.get("eh") == cur:
                cursor_stall_since.setdefault("eh", time.time())
                stalled = (time.time() - cursor_stall_since["eh"]) / 60
                if stalled > STALL_MINUTES and lanes.alive("eh_list"):
                    ev(f"列表游标 {stalled:.0f} 分钟未动（{cur}）→ 重启通道", "warn")
                    lanes.start("eh_list", force=True)
                    cursor_stall_since["eh"] = time.time()
            else:
                cursor_stall_since.pop("eh", None)
            last_cursor["eh"] = cur


        # 定期重建标签明细表（gallery_tag），否则统计库只认得旧标签
        if a.tag_rebuild_every > 0 and rounds % a.tag_rebuild_every == 0:
            t0 = time.time()
            try:
                r = subprocess.run([PY, "-u", os.path.join(HERE, "tag_index.py"), "build"],
                                   cwd=HERE, capture_output=True, text=True, timeout=1800,
                                   creationflags=NOWIN)
                tail = [l for l in (r.stdout or "").splitlines() if "build" in l]
                ev(f"标签明细表已重建（{time.time()-t0:.0f}s）{tail[-1] if tail else ''}",
                   "info" if r.returncode == 0 else "error")
            except Exception as e:
                ev(f"标签明细表重建异常: {e}", "error")

        # 定期重建统计库（仪表盘的聚合表才不会滞后）
        if a.stats_every > 0 and rounds % a.stats_every == 0:
            t0 = time.time()
            try:
                r = subprocess.run([PY, os.path.join(HERE, "stats.py")],
                                   cwd=HERE, capture_output=True, text=True, timeout=600,
                                   creationflags=NOWIN)
                ok = r.returncode == 0
                ev(f"统计库{'已刷新' if ok else '刷新失败'}（{time.time()-t0:.0f}s）",
                   "info" if ok else "error")
            except Exception as e:
                ev(f"统计库刷新异常: {e}", "error")

        hist.append({"t": time.strftime("%H:%M:%S"), **s})

        # 速率（用最近 10 个采样点）
        rate = {}
        if len(hist) >= 2:
            first, last = hist[0], hist[-1]
            for k in ("eh_total", "eh_favs", "jm_total", "jm_detail"):
                if k in first and k in last:
                    dt = max(1, rounds_elapsed(hist))
                    rate[k] = round((last[k] - first[k]) / dt, 2)

        state = {
            "updated": now(),
            "round": rounds,
            "stats": s,
            "rate_per_s": rate,
            "lanes": lane_state,
            "instances": inst,
            "ports": {str(k): v for k, v in ports.items()},
            "events": list(events)[-25:],
            "history": list(hist)[-60:],
        }
        # jm_full 独占进程的进度（如果有）
        try:
            jf = os.path.join(HERE, "logs", "jm_full_status.json")
            if os.path.exists(jf):
                state["jm_full"] = json.load(open(jf, encoding="utf-8"))
        except Exception:
            pass
        write_state(state)

        if a.once:
            print(json.dumps(state, ensure_ascii=False, indent=1)[:2000])
            return
        time.sleep(a.interval)


def rounds_elapsed(hist):
    """从历史点的时间戳估算跨度（秒）"""
    try:
        a = hist[0]["t"]
        b = hist[-1]["t"]
        ta = time.mktime(time.strptime(a, "%H:%M:%S"))
        tb = time.mktime(time.strptime(b, "%H:%M:%S"))
        d = tb - ta
        return d if d > 0 else 86400 + d
    except Exception:
        return 30 * len(hist)


if __name__ == "__main__":
    main()
