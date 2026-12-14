# -*- coding: utf-8 -*-
"""把压缩后的 CSV 作为 GitHub Release 附件上传（用 git credential 里的 token）"""
import json
import os
import subprocess
import sys
import urllib.request


def get_token():
    p = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
                       capture_output=True, text=True, cwd=os.path.dirname(os.path.abspath(__file__)))
    for line in p.stdout.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1]
    raise SystemExit("no token")


REPO = "SHUIZHILANLL/eh-jm-heat-harvester"
TAG = "data-2026-12-14"
FILES = ["eh_gallery.csv.gz", "jm_album.csv.gz", "eh_tags.csv.gz", "jm_tags.csv.gz"]
HERE = os.path.dirname(os.path.abspath(__file__))
REL = os.path.join(HERE, "release")


def api(method, url, data=None, ctype="application/json", raw=False):
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {TOKEN}")
    req.add_header("Accept", "application/vnd.github+json")
    if ctype:
        req.add_header("Content-Type", ctype)
    with urllib.request.urlopen(req, timeout=120) as r:
        body = r.read()
        return json.loads(body) if body and not raw else body


TOKEN = get_token()
# 1) 创建（或复用）release
try:
    rel = api("GET", f"https://api.github.com/repos/{REPO}/releases/tags/{TAG}")
except Exception:
    rel = api("POST", f"https://api.github.com/repos/{REPO}/releases", json.dumps({
        "tag_name": TAG, "name": f"数据快照 {TAG}",
        "body": "E-H + JM 明细与标签统计（CSV，gzip 压缩）\n\n"
                "- eh_gallery.csv.gz：E-H 画廊全明细\n- jm_album.csv.gz：JM 专辑全明细\n"
                "- eh_tags.csv.gz / jm_tags.csv.gz：跨站标签统计\n\n"
                "解压：`gzip -d *.gz`（Windows 可用 7-Zip）",
        "draft": False, "prerelease": False}).encode())

print("release:", rel.get("html_url"))

# 2) 已有附件则先删
for a in rel.get("assets", []):
    if a["name"] in FILES:
        api("DELETE", f"https://api.github.com/repos/{REPO}/releases/assets/{a['id']}")
        print("  删除旧附件", a["name"])

# 3) 上传
for f in FILES:
    p = os.path.join(REL, f)
    if not os.path.exists(p):
        print("跳过", f)
        continue
    size = os.path.getsize(p)
    url = f"https://uploads.github.com/repos/{REPO}/releases/{rel['id']}/assets?name={f}"
    with open(p, "rb") as fh:
        data = fh.read()
    res = api("POST", url, data, ctype="application/gzip")
    print(f"  上传 {f}  {size/1e6:.1f} MB → {res.get('browser_download_url')}")
