# -*- coding: utf-8 -*-
"""
Clash 节点池：/24 去重 + 封禁自动轮换

核心事实（由 node_probe.py 实测得出）：
  - 33 个节点里只有 18 个独立出口 IP、13 个独立 /24
  - E-H 按 IP / 网段封，所以"并发名额 = 独立 /24 数"，不是节点数
  - 换节点时 cookie 不用换（cookie 绑账号，封禁绑 IP）

用法：
    from proxy_pool import ProxyPool
    pool = ProxyPool()                 # 读 nodes_pool.json
    pool.switch_to(pool.best_index())  # 切到最快的一段
    requests.get(url, proxies=pool.proxies)
    pool.rotate("ban")                 # 被封了就切下一段
"""
from __future__ import annotations

import json
import os
import time

import requests

DEF_CTRL = "http://127.0.0.1:9090"
DEF_GROUP = os.environ.get("EH_PROXY_GROUP", "")   # 订阅里的代理组名，留空=自动选第一个
DEF_MIXED = "http://127.0.0.1:7890"
POOL_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "nodes_pool.json")
SECRET_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "clash_run", "secret.txt"
)


def load_secret(path=SECRET_FILE):
    """从 clash_run/secret.txt 读 API 密钥（clash_run.ps1 生成）"""
    try:
        with open(path, encoding="utf-8-sig") as f:   # utf-8-sig: 兼容 BOM
            return f.read().strip() or None
    except OSError:
        return None


def ensure_running(ctrl=DEF_CTRL, secret=None, log=print, quiet=False) -> bool:
    """检查独立 mihomo 实例，不在就直接 Popen 拉起（不经过 powershell，避免嵌套卡住）"""
    secret = secret or load_secret()
    h = {"Authorization": f"Bearer {secret}"} if secret else {}

    def alive():
        try:
            requests.get(ctrl + "/version", headers=h, timeout=2).raise_for_status()
            return True
        except Exception:
            return False

    if alive():
        return True

    here = os.path.dirname(os.path.abspath(__file__))
    run = os.path.join(here, "clash_run")
    cfg = os.path.join(run, "config.yaml")
    exe_cands = [
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "eh-mihomo.exe"),
        os.path.join(run, "verge-mihomo.exe"),
        os.path.join(run, "mihomo.exe"),
    ]
    exe = next((e for e in exe_cands if os.path.exists(e)), None)
    if not exe or not os.path.exists(cfg):
        if not quiet:
            log(f"[pool] 实例未运行，且找不到可执行文件或 {cfg}")
        return False

    if not quiet:
        log(f"[pool] 实例未运行 → 直接拉起 {os.path.basename(exe)}")
    import subprocess
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | NEW_PROCESS_GROUP
    subprocess.Popen(
        [exe, "-d", run, "-f", cfg],
        cwd=run,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **kw,
    )
    for _ in range(30):
        if alive():
            return True
        time.sleep(0.4)
    if not quiet:
        log("[pool] 拉起失败，看 clash_run/err.log")
    return False


def seg_of(ip: str) -> str:
    """/24 归并；IPv6 用前三段"""
    ip = (ip or "").split()[0]
    if not ip:
        return "?"
    if ip.count(".") == 3:
        return ".".join(ip.split(".")[:3]) + ".0/24"
    if ":" in ip:
        return "v6:" + ip.rsplit(":", 2)[0]
    return "?"


class ClashController:
    def __init__(self, ctrl=DEF_CTRL, secret=None, timeout=10):
        self.ctrl = ctrl.rstrip("/")
        self.timeout = timeout
        self.s = requests.Session()
        self.s.trust_env = False
        if secret:
            self.s.headers["Authorization"] = "Bearer " + secret

    def _req(self, path, method="GET", **kw):
        r = self.s.request(method, self.ctrl + path, timeout=self.timeout, **kw)
        r.raise_for_status()
        return r.json() if r.text.strip() else {}

    def current(self, group=DEF_GROUP):
        return self._req(f"/proxies/{requests.utils.quote(group, safe='')}").get("now")

    def switch(self, group, node) -> bool:
        try:
            self._req(
                f"/proxies/{requests.utils.quote(group, safe='')}",
                method="PUT",
                json={"name": node},
            )
            time.sleep(0.6)
            return self.current(group) == node
        except Exception:
            return False

    def delay(self, node, timeout=5000):
        try:
            d = self._req(
                f"/proxies/{requests.utils.quote(node, safe='')}/delay",
                params={"url": "http://www.gstatic.com/generate_204", "timeout": timeout},
            )
            return d.get("delay", -1)
        except Exception:
            return -1


class ProxyPool:
    def __init__(
        self,
        pool_file=POOL_FILE,
        ctrl=DEF_CTRL,
        group=DEF_GROUP,
        mixed=DEF_MIXED,
        secret=None,
        allow_mult=("1x",),
        allow_v6=False,
        autostart=True,
        log=print,
    ):
        self.ctrl = ClashController(ctrl, secret=secret or load_secret())
        if autostart:
            ensure_running(ctrl, secret=secret or load_secret(), log=log)
        self.group = group
        self.mixed = mixed
        self.log = log
        self.dead: dict[str, float] = {}

        with open(pool_file, encoding="utf-8") as f:
            rows = json.load(f)

        rows = [r for r in rows if r.get("mult") in allow_mult]
        # 组名不是节点：切到 url-test 组等于让 Clash 随机挑（可能挑到被封的）
        rows = [r for r in rows if not any(k in r["node"] for k in ("自动选择", "自动", "选择组"))]
        if not allow_v6:
            rows = [r for r in rows if "." in (r.get("ip") or "").split()[0]]

        # 每个 /24 只留延迟最低的节点当代表 —— 换节点不换段等于没换
        best: dict[str, dict] = {}
        for r in rows:
            s = seg_of(r["ip"])
            if s not in best or r["delay"] < best[s]["delay"]:
                best[s] = dict(r, seg=s)

        self.segments = sorted(best.values(), key=lambda r: r["delay"])
        self.idx = 0
        self.log(f"[pool] {len(rows)} 个候选节点 → {len(self.segments)} 个独立网段")

    # --- 基本面 -----------------------------------------------------------
    @property
    def proxies(self):
        return {"http": self.mixed, "https": self.mixed}

    def best_index(self) -> int:
        return 0

    def current(self) -> dict:
        return self.segments[self.idx]

    def alive(self) -> int:
        now = time.time()
        return sum(1 for s in self.segments if self.dead.get(s["node"], 0) <= now)

    def summary(self) -> str:
        return " / ".join(
            f"{s['node']}({s['ip'].split()[0]},{s['delay']}ms)" for s in self.segments
        )

    # --- 切换 -------------------------------------------------------------
    def switch_to(self, i: int) -> bool:
        seg = self.segments[i]
        if self.ctrl.switch(self.group, seg["node"]):
            self.idx = i
            self.log(f"[pool] → {seg['node']}  {seg['ip'].split()[0]}  {seg['seg']}")
            return True
        self.log(f"[pool] × 切换失败 {seg['node']}")
        self.mark_dead(seg["node"], 300)
        return False

    def rotate(self, reason="ban") -> bool:
        """切到下一条网段（跳过已知死节点），全部失败返回 False"""
        n = len(self.segments)
        if n <= 1:
            self.log(f"[pool] 只剩 1 段，无法轮换（{reason}）")
            return False
        for step in range(1, n + 1):
            i = (self.idx + step) % n
            seg = self.segments[i]
            if self.dead.get(seg["node"], 0) > time.time():
                continue
            if self.switch_to(i):
                return True
        self.log("[pool] 所有网段都不可用，请更新订阅或等封禁到期")
        return False

    def mark_dead(self, node=None, ttl=1800):
        node = node or self.current()["node"]
        self.dead[node] = time.time() + ttl
        self.log(f"[pool] ✗ {node} 打入冷宫 {ttl}s")


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--ctrl", default=DEF_CTRL)
    ap.add_argument("--group", default=DEF_GROUP)
    ap.add_argument("--all-mult", action="store_true", help="包含 2x/5x 节点")
    ap.add_argument("--v6", action="store_true", help="包含 IPv6 出口")
    ap.add_argument("--switch", type=int, default=None, help="切到第 N 段")
    a = ap.parse_args()

    mult = ("1x", "2x", "5x") if a.all_mult else ("1x",)
    p = ProxyPool(ctrl=a.ctrl, group=a.group, allow_mult=mult, allow_v6=a.v6)
    for i, s in enumerate(p.segments):
        print(f"  [{i:2d}] {s['node']:<22} {s['delay']:>4}ms  {s['ip']:<24} {s['seg']}")
    print(f" 当前: {p.ctrl.current(p.group)}")
    if a.switch is not None:
        print("切换:", "成功" if p.switch_to(a.switch) else "失败")
