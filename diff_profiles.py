import json
import os
import re

BASE = os.path.join(os.environ["APPDATA"], "io.github.clash-verge-rev.clash-verge-rev",
                    "profiles")
HERE = os.path.dirname(os.path.abspath(__file__))


def parse_profile(path):
    s = open(path, encoding="utf-8", errors="ignore").read()
    if "proxies:" not in s:
        return []
    blk = s.split("proxies:", 1)[1].split("proxy-groups:", 1)[0]
    out = []
    for b in re.findall(r"-\s*\{([^}]*)\}", blk):
        if "type: vless" not in b and "type: ss" not in b and "type: trojan" not in b:
            continue

        def q(k):
            m = re.search(k + r":\s*'?([^',}]+)", b)
            return m.group(1).strip() if m else ""

        out.append({"name": q("name"), "server": q("server"), "port": q("port"),
                    "type": q("type"), "uuid": q("uuid")[:8]})
    return out


def imported():
    keys = set()
    for d in ("clash_run", "clash_run2", "clash_run3", "clash_run4"):
        p = os.path.join(HERE, d, "config.yaml")
        if not os.path.exists(p):
            continue
        try:
            for x in json.load(open(p, encoding="utf-8")).get("proxies", []):
                keys.add((x.get("server"), str(x.get("port")), (x.get("uuid") or "")[:8]))
        except Exception:
            pass
    return keys


have = imported()
for f in ("RnJxQthYZEGW.yaml", "RGCeBzUsEmVw.yaml"):
    path = os.path.join(BASE, f)
    if not os.path.exists(path):
        print(f"{f}: 不存在")
        continue
    nodes = parse_profile(path)
    uniq = {}
    for n in nodes:
        uniq.setdefault((n["server"], n["port"], n["uuid"]), n)
    new = [k for k in uniq if k not in have]
    print(f"\n{f}: {len(nodes)} 节点 → 去重 {len(uniq)}，其中未导入 {len(new)}")
    for k in new[:15]:
        n = uniq[k]
        print(f"   + {n['name'][:24]:<26} {k[0]}:{k[1]}  {n['type']}")
