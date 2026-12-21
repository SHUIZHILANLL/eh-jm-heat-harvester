import json
import os

import yaml

BASE = os.path.join(os.environ["APPDATA"], "io.github.clash-verge-rev.clash-verge-rev", "profiles")
HERE = os.path.dirname(os.path.abspath(__file__))


def load_any(p):
    with open(p, encoding="utf-8", errors="ignore") as f:
        txt = f.read()
    try:
        return yaml.safe_load(txt)
    except Exception:
        try:
            return json.loads(txt)
        except Exception:
            return None


def key(n):
    return (str(n.get("server")), str(n.get("port")), str(n.get("type")))


have = {}
for d in ("clash_run", "clash_run2", "clash_run3", "clash_run4"):
    p = os.path.join(HERE, d, "config.yaml")
    if not os.path.exists(p):
        continue
    j = load_any(p)
    if not j:
        print("无法解析", d)
        continue
    ps = j.get("proxies") or []
    for n in ps:
        have[key(n)] = d
    print(f"{d}: {len(ps)} proxies, listeners {len(j.get('listeners') or [])}")

for f in ("RnJxQthYZEGW.yaml", "RGCeBzUsEmVw.yaml"):
    j = load_any(os.path.join(BASE, f))
    ps = j.get("proxies") or []
    uniq = {}
    for n in ps:
        uniq.setdefault(key(n), n)
    new = [k for k in uniq if k not in have]
    print(f"\n{f}: {len(ps)} proxies, dedup {len(uniq)}, new vs our configs: {len(new)}")
    for k in new[:25]:
        n = uniq[k]
        print("   +", str(n.get("name"))[:30], "|", k[0], k[1], k[2], "| uuid/pw", str(n.get("uuid") or n.get("password"))[:10])
