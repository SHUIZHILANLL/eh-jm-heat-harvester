import json
import subprocess
import urllib.request

REPO = "SHUIZHILANLL/eh-jm-heat-harvester"


def tok():
    p = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
                       capture_output=True, text=True,
                       cwd=r"C:\Users\UFO\Desktop\wngzhan\eh_stack")
    return [l.split("=", 1)[1] for l in p.stdout.splitlines() if l.startswith("password=")][0]


T = tok()


def api(method, url, payload=None, accept="application/vnd.github+json"):
    data = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + T)
    req.add_header("Accept", accept)
    if data:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


r = api("PATCH", f"https://api.github.com/repos/{REPO}", {
    "description": "爬虫工程学习：E-Hentai / JMComic 元数据与热度采集 —— 限流、分页、代理池、断点续跑、跨站合并全记录 | crawler engineering notes",
})
print("description:", r["description"])

t = api("PUT", f"https://api.github.com/repos/{REPO}/topics",
        {"names": ["crawler", "web-scraping", "python", "learning", "rate-limiting",
                   "e-hentai", "jmcomic", "sqlite", "dataset", "anti-ban"]},
        accept="application/vnd.github.mercy-preview+json")
print("topics:", t.get("names"))
