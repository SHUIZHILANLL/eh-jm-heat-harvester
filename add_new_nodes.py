# -*- coding: utf-8 -*-
"""把两个订阅里的新节点加入采集用 mihomo 实例，并各加一个监听端口。"""
import json
import os

import yaml

APPDATA = os.environ["APPDATA"]
BASE = os.path.join(APPDATA, "io.github.clash-verge-rev.clash-verge-rev", "profiles")
HERE = os.path.dirname(os.path.abspath(__file__))

# ---- 三毛（clash_run/config.yaml, YAML）新增：日本aws-3 -> 7921 ----
prof = yaml.safe_load(open(os.path.join(BASE, "RnJxQthYZEGW.yaml"), encoding="utf-8", errors="ignore"))
newjp = [p for p in prof["proxies"] if p.get("name") == "日本aws-3"]
assert newjp, "找不到 日本aws-3"
cfg_path = os.path.join(HERE, "clash_run", "config.yaml")
cfg = yaml.safe_load(open(cfg_path, encoding="utf-8"))
have = {p.get("name") for p in cfg["proxies"]}
if "日本aws-3" not in have:
    cfg["proxies"].append(newjp[0])
if not any(l.get("port") == 7921 for l in cfg.get("listeners", [])):
    cfg.setdefault("listeners", []).append({"name": "in-jp3", "type": "mixed", "port": 7921,
                                            "listen": "127.0.0.1", "proxy": "日本aws-3"})
yaml.safe_dump(cfg, open(cfg_path, "w", encoding="utf-8"), allow_unicode=True, sort_keys=False)
print("clash_run: added 日本aws-3 + listener 7921")

# ---- 凉心（clash_run3/config.yaml, JSON）新增：🇭🇰香港高速02|BGP|CMCU -> 7922 ----
prof2 = yaml.safe_load(open(os.path.join(BASE, "RGCeBzUsEmVw.yaml"), encoding="utf-8", errors="ignore"))
name2 = "🇭🇰香港高速02|BGP|CMCU"
newhk = [p for p in prof2["proxies"] if p.get("name") == name2]
assert newhk, "找不到新香港节点 " + name2
p3 = os.path.join(HERE, "clash_run3", "config.yaml")
cfg3 = json.load(open(p3, encoding="utf-8"))
have3 = {p.get("name") for p in cfg3["proxies"]}
if name2 not in have3:
    cfg3["proxies"].append(newhk[0])
if not any(l.get("port") == 7922 for l in cfg3.get("listeners", [])):
    cfg3.setdefault("listeners", []).append({"name": "lx13", "type": "mixed", "port": 7922,
                                            "listen": "127.0.0.1", "proxy": name2})
json.dump(cfg3, open(p3, "w", encoding="utf-8"), ensure_ascii=False)
print("clash_run3: added", name2, "+ listener 7922")
