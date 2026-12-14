import json
import os
import subprocess
import urllib.request

REPO = "SHUIZHILANLL/eh-jm-heat-harvester"


def token():
    p = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
                       capture_output=True, text=True, cwd=os.path.dirname(os.path.abspath(__file__)))
    for line in p.stdout.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1]
    raise SystemExit("no token")


TOK = token()


def api(method, url, payload=None):
    data = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {TOK}")
    req.add_header("Accept", "application/vnd.github+json")
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except Exception as e:
        return {"error": str(e)}


info = api("PATCH", f"https://api.github.com/repos/{REPO}", {
    "description": "E-Hentai + JMComic metadata & popularity dataset (655k rows) + crawler stack | 两个站点的本子元数据与热度数据集",
    "homepage": "",
    "topics": ["dataset", "metadata", "e-hentai", "jmcomic", "manga", "scraper", "sqlite",
               "python", "open-data"],
})
print("description:", info.get("description"))
print("topics:", info.get("topics"))

# 公开仓库
pub = api("PATCH", f"https://api.github.com/repos/{REPO}", {"private": False})
print("private:", pub.get("private"), "| visibility:", pub.get("visibility"),
      "| err:", pub.get("error"))
print("url:", pub.get("html_url"))
