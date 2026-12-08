# -*- coding: utf-8 -*-
"""
Clash / Mihomo 节点 × E-Hentai 可用性探针

用途：
  1. 通过 Clash external-controller 逐个切节点（切节点是全局状态，必须串行）
  2. 每个节点测：clash 延迟 / 出口 IP+地区 / e-hentai.org 可达 / exhentai.org 可达 / 封禁与配额信号
  3. 输出可用节点表 + nodes_ok.json（给爬虫的节点池用）

依赖：pip install requests

用法：
  python node_probe.py                        # 默认读 127.0.0.1:9090
  python node_probe.py --secret 你的secret     # 配了 secret 就带上
  python node_probe.py --only 香港 --only 日本  # 只测名字含关键词的节点
  python node_probe.py --ban-test              # 额外测 e-hentai 详情页（更准，但更慢）

注意：
  - 探针跑的时候别用同一个 Clash 干别的，节点会被切走。
  - 测完最后会尽量切回原来的节点。
"""
import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import requests

# --- 这些域名在订阅规则里被 REJECT，别用来测出口 IP -------------------------
BAD_IP_SERVICES = ("api.ip.sb", "ipapi.co", "api.ipapi.is", "ipwho.is")


class Clash:
    def __init__(self, ctrl, secret=None, timeout=10):
        self.ctrl = ctrl.rstrip("/")
        self.timeout = timeout
        self.s = requests.Session()
        if secret:
            self.s.headers["Authorization"] = "Bearer " + secret

    def _req(self, path, method="GET", **kw):
        r = self.s.request(method, self.ctrl + path, timeout=self.timeout, **kw)
        r.raise_for_status()
        return r.json() if r.text.strip() else {}

    def groups(self):
        data = self._req("/proxies")
        out = {}
        for name, info in data.get("proxies", {}).items():
            if info.get("type") in ("Selector", "URLTest", "Fallback", "LoadBalance"):
                out[name] = info
        return out

    def delay(self, node, url="http://www.gstatic.com/generate_204", timeout=5000):
        try:
            d = self._req(
                f"/proxies/{requests.utils.quote(node, safe='')}/delay",
                params={"url": url, "timeout": timeout},
            )
            return d.get("delay", -1)
        except Exception:
            return -1

    def switch(self, group, node):
        self._req(
            f"/proxies/{requests.utils.quote(group, safe='')}",
            method="PUT",
            json={"name": node},
        )

    def current(self, group):
        try:
            return self._req(f"/proxies/{requests.utils.quote(group, safe='')}").get("now")
        except Exception:
            return None


def mult(note: str) -> str:
    """从节点名里读计费倍率，N倍率 => Nx；没有则 1x"""
    m = re.search(r"(\d+(?:\.\d+)?)\s*倍率", note)
    return (m.group(1) + "x") if m else "1x"


def jump_filter(nodes):
    """过滤掉自带的假节点/占位节点"""
    bad = re.compile(r"更新订阅|官网|剩余|过期|流量|到期|127\.0\.0\.1")
    return [n for n in nodes if not bad.search(n)]


P = {
    "http": "http://127.0.0.1:7890",
    "https": "http://127.0.0.1:7890",
}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

BAN_PAT = re.compile(r"temporarily banned|excessive pageloads", re.I)
PANDA_PAT = re.compile(r"Sad Panda|gallery is not available", re.I)


def get(url, method="GET", tries=2, **kw):
    last = ""
    for i in range(tries):
        try:
            r = requests.request(
                method, url, proxies=P, timeout=25,
                headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"},
                **kw,
            )
            return r
        except Exception as e:
            last = type(e).__name__
            time.sleep(1 + i)
    raise RuntimeError(last or "fail")


def exit_ip():
    """出口 IP —— 避开被 REJECT 的那几个域名"""
    for url, key in (
        ("https://ifconfig.me/ip", None),
        ("http://ip-api.com/json/?fields=query,countryCode,isp", "query"),
        ("https://www.cloudflare.com/cdn-cgi/trace", "trace"),
    ):
        try:
            r = get(url)
            t = r.text.strip()
            if key is None:
                return t.split()[0]
            if key == "query":
                j = r.json()
                return f"{j.get('query')} {j.get('countryCode','')} {j.get('isp','')[:22]}"
            m = re.search(r"^ip=(.+)$", t, re.M)
            if m:
                return m.group(1)
        except Exception:
            continue
    return "?"


def probe_eh(ban_test=False):
    """返回 (e站状态, ex站状态, 备注)"""
    e_st, ex_st, note = "-", "-", ""

    try:
        r = get("https://e-hentai.org/")
        if BAN_PAT.search(r.text):
            e_st, note = "BANNED", "IP 已被临时封"
        elif r.status_code == 200 and "e-hentai" in r.text.lower():
            e_st = "OK"
        elif r.status_code == 509:
            e_st = "509"
        else:
            e_st = f"HTTP{r.status_code}"
    except Exception as e:
        e_st = "FAIL"
        note = str(e)[:40]

    try:
        r = get("https://exhentai.org/")
        if BAN_PAT.search(r.text):
            ex_st = "BANNED"
        elif r.status_code == 200:
            # 未登录时 exhentai 返回 200 + 空 body（新版 Sad Panda），可达即算 OK
            ex_st = "PANDA" if PANDA_PAT.search(r.text) else "OK"
        else:
            ex_st = f"HTTP{r.status_code}"
    except Exception:
        ex_st = "FAIL"

    if ban_test:
        # 抓一个详情页确认 favcount 能读出来（最真实的可用性判据）
        try:
            html = get("https://e-hentai.org/?page=0").text
            m = re.search(r"/g/(\d+)/([0-9a-f]{10})/", html)
            if m:
                gid, tok = m.group(1), m.group(2)
                d = get(f"https://e-hentai.org/g/{gid}/{tok}/").text
                note = "favcount=OK" if re.search(r'id="favcount"', d) else "favcount=MISS"
        except Exception:
            note = (note + " detail-fail").strip()

    return e_st, ex_st, note


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ctrl", default="http://127.0.0.1:9090")
    ap.add_argument("--secret", default=None)
    ap.add_argument("--group", default=None, help="选择组名，默认自动挑第一个 Selector")
    ap.add_argument("--only", action="append", default=None, help="只测名字含该关键词的节点")
    ap.add_argument("--ban-test", action="store_true")
    ap.add_argument("--out", default="nodes_ok.json")
    ap.add_argument("--skip-ip", action="store_true", help="跳过出口 IP 探测（更快）")
    a = ap.parse_args()

    cli = Clash(a.ctrl, a.secret)
    try:
        gs = cli.groups()
    except Exception as e:
        print(f"[!] 连不上 Clash API {a.ctrl}: {e}")
        print("    确认 Clash/Mihomo 在跑，且订阅里有 external-controller: 127.0.0.1:9090")
        sys.exit(2)

    # 关键：必须排除 GLOBAL（它也是 Selector），否则切的是全局组，规则模式下根本不生效
    group = a.group or next(
        (n for n, i in gs.items() if i.get("type") == "Selector" and n.upper() != "GLOBAL"),
        None,
    )
    if not group:
        print("[!] 没有找到 Selector 组，用 --group 指定")
        sys.exit(2)

    nodes = jump_filter(gs[group]["all"])
    if a.only:
        nodes = [n for n in nodes if any(k in n for k in a.only)]
    origin = cli.current(group)
    print(f"[*] 组: {group}   候选 {len(nodes)} 个节点   当前: {origin}\n")

    hdr = f"{'节点':<26}{'倍率':<6}{'延迟':<8}{'e站':<8}{'ex站':<8}{'出口IP':<40}备注"
    print(hdr)
    print("-" * len(hdr))

    rows = []
    for n in nodes:
        try:
            cli.switch(group, n)
        except Exception as e:
            print(f"{n:<26} 切换失败 {e}")
            continue
        time.sleep(0.6)
        now = cli.current(group)
        if now != n:
            print(f"{n:<26} 切换未生效 (now={now})")
            continue

        d = cli.delay(n)
        ip = "-" if a.skip_ip or d < 0 else exit_ip()
        if d < 0:
            e_st = ex_st = "TIMEOUT"
            note = "节点不通"
        else:
            e_st, ex_st, note = probe_eh(a.ban_test)

        ok = e_st == "OK" and ex_st in ("OK", "PANDA")
        rows.append({
            "node": n, "mult": mult(n), "delay": d,
            "e": e_st, "ex": ex_st, "ip": ip, "note": note, "usable": ok,
        })
        print(f"{n:<26}{mult(n):<6}{str(d):<8}{e_st:<8}{ex_st:<8}{str(ip):<40}{note}")

    if origin:
        try:
            cli.switch(group, origin)
            print(f"\n[*] 已切回原节点: {origin}")
        except Exception:
            pass

    usable = sorted([r for r in rows if r["usable"]],
                    key=lambda r: (r["mult"] != "1x", r["delay"]))
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump({"group": group, "all": rows, "usable": [r["node"] for r in usable]},
                  f, ensure_ascii=False, indent=2)

    print(f"\n[+] 可用 {len(usable)}/{len(rows)}  →  {a.out}")

    # 关键：节点数 != 出口 IP 数。E-H 按 IP 段封，同段节点等于同一个"名额"
    segs = {}
    for r in usable:
        ip = (r["ip"] or "").split()[0]
        seg = ".".join(ip.split(".")[:2]) if ip.count(".") == 3 else "?"
        segs.setdefault(seg, []).append(r["node"])
    print(f"[+] 独立出口网段 {len(segs)} 个（真正可用的并发上限参考）：")
    for seg, ns in sorted(segs.items(), key=lambda kv: -len(kv[1])):
        print(f"    {seg}.x.x  ← {len(ns)} 个节点: {', '.join(ns[:4])}{' …' if len(ns) > 4 else ''}")

    if usable:
        print("[+] 推荐顺序（1x 倍率优先、延迟低的靠前）：")
        for r in usable[:10]:
            print(f"    {r['node']}  ({r['mult']}, {r['delay']}ms, {r['ip']})")


if __name__ == "__main__":
    main()
