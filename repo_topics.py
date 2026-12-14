import json
import os
import subprocess
import urllib.request

REPO = "SHUIZHILANLL/eh-jm-heat-harvester"


def token():
    p = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
                       capture_output=True, text=True,
                       cwd=os.path.dirname(os.path.abspath(__file__)))
    for line in p.stdout.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1]


TOK = token()

# topics 用 mercy-preview accept
data = json.dumps({"names": ["dataset", "metadata", "e-hentai", "jmcomic", "manga",
                             "scraper", "sqlite", "python", "open-data"]}).encode()
req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/topics", data=data, method="PUT")
req.add_header("Authorization", f"Bearer {TOK}")
req.add_header("Accept", "application/vnd.github.mercy-preview+json")
req.add_header("Content-Type", "application/json")
try:
    with urllib.request.urlopen(req, timeout=60) as r:
        print("topics:", json.loads(r.read()).get("names"))
except Exception as e:
    print("topics 设置失败:", e)

# 匿名访问测试
for u in (f"https://api.github.com/repos/{REPO}",
          f"https://raw.githubusercontent.com/{REPO}/main/README.md",
          f"https://github.com/{REPO}/releases/tag/data-2026-12-14"):
    try:
        req = urllib.request.Request(u, headers={"User-Agent": "curl/8"})
        with urllib.request.urlopen(req, timeout=30) as r:
            print("匿名", r.status, u[:70], "size", len(r.read()))
    except Exception as e:
        print("匿名失败", u[:70], e)
