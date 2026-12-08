# -*- coding: utf-8 -*-
"""
把 vless 订阅转换成 mihomo 配置 + 每节点一个监听端口

用法：
    python sub_import.py                 # 读 sub_liangxin.txt，生成 clash_run3/config.yaml
    python sub_import.py --limit 12      # 只取前 12 个节点
生成后由 start 脚本拉起实例，端口从 7901 开始。
"""
import argparse
import base64
import json
import os
import re
import sys
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
RUN = os.path.join(HERE, "clash_run3")
BASE_PORT = 7901
MIXED = 7900
CTRL = "127.0.0.1:9092"
# API 密钥每次生成随机值，写入 clash_run3/secret.txt（已在 .gitignore 里排除）
SECRET = __import__("secrets").token_hex(8)


def decode_sub(path):
    raw = open(path, encoding="utf-8", errors="ignore").read().strip()
    if "://" in raw:
        return raw
    raw = re.sub(r"\s+", "", raw)
    pad = raw + "=" * (-len(raw) % 4)
    return base64.b64decode(pad).decode("utf-8", "ignore")


def parse_vless(uri):
    u = urllib.parse.urlparse(uri)
    if u.scheme != "vless":
        return None
    q = dict(urllib.parse.parse_qsl(u.query))
    name = urllib.parse.unquote(u.fragment) or f"{u.hostname}:{u.port}"

    p = {
        "name": name.replace(",", " ").replace("|", "-")[:40],
        "type": "vless",
        "server": u.hostname,
        "port": u.port or 443,
        "uuid": (u.username or ""),
        "udp": True,
        "tls": True,
        "skip-cert-verify": True,
    }
    net = q.get("type") or "tcp"
    if net == "tcp":
        p["network"] = "tcp"
    elif net in ("ws", "grpc", "h2"):
        p["network"] = net
        if net == "ws":
            p["ws-opts"] = {"path": q.get("path") or "/"}
            if q.get("host"):
                p["ws-opts"]["headers"] = {"Host": q["host"]}

    if q.get("flow"):
        p["flow"] = q["flow"]
    if q.get("security") == "reality":
        p["tls"] = True
        p["servername"] = q.get("sni") or ""
        p["reality-opts"] = {
            "public-key": q.get("pbk") or "",
            "short-id": q.get("sid") or "",
        }
        p.pop("skip-cert-verify", None)
    else:
        if q.get("sni"):
            p["servername"] = q["sni"]
    if q.get("fp"):
        p["client-fingerprint"] = q["fp"]
    p.pop("network", None) if p.get("network") == "tcp" else None
    return p


def build(limit=12, base_port=BASE_PORT):
    txt = decode_sub(os.path.join(HERE, "sub_liangxin.txt"))
    uris = [l.strip() for l in txt.splitlines() if l.strip().startswith("vless://")]
    proxies, seen = [], set()
    for uri in uris:
        p = parse_vless(uri)
        if not p:
            continue
        key = (p["server"], p["port"], p["uuid"][:8])
        if key in seen:
            continue
        seen.add(key)
        proxies.append(p)
        if len(proxies) >= limit:
            break

    if not proxies:
        print("[!] 没解析出节点")
        return 0

    names = [p["name"] for p in proxies]
    listeners = []
    for i, n in enumerate(names):
        listeners.append({
            "name": f"lx{i}", "type": "mixed", "port": base_port + i,
            "listen": "127.0.0.1", "proxy": n,
        })

    cfg = {
        "mixed-port": MIXED,
        "allow-lan": False,
        "mode": "rule",
        "log-level": "warning",
        "external-controller": CTRL,
        "secret": SECRET,
        "dns": {
            "enable": True, "ipv6": False, "enhanced-mode": "fake-ip",
            "fake-ip-range": "198.18.0.1/16",
            "nameserver": ["223.5.5.5", "119.29.29.29"],
        },
        "proxies": proxies,
        "proxy-groups": [
            {"name": "LX", "type": "select", "proxies": names},
            {"name": "AUTO", "type": "url-test", "proxies": names,
             "url": "http://www.gstatic.com/generate_204", "interval": 300},
        ],
        "listeners": listeners,
        "rules": ["MATCH,LX"],
    }

    os.makedirs(RUN, exist_ok=True)
    with open(os.path.join(RUN, "config.yaml"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)   # JSON 也是合法 YAML
    with open(os.path.join(RUN, "secret.txt"), "w", encoding="utf-8") as f:
        f.write(SECRET)
    with open(os.path.join(RUN, "ports.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(str(base_port + i) for i in range(len(proxies))))

    print(f"[+] 生成 {len(proxies)} 个节点 → {RUN}\\config.yaml")
    print(f"    混合端口 {MIXED}   API {CTRL}   节点端口 {base_port}..{base_port+len(proxies)-1}")
    for p in proxies[:6]:
        print(f"    - {p['name'][:34]:<36}{p['server']}:{p['port']}")
    if len(proxies) > 6:
        print(f"    … 其余 {len(proxies)-6} 个")
    return len(proxies)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=12)
    a = ap.parse_args()
    sys.exit(0 if build(a.limit) else 1)
