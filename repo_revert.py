import json
import subprocess
import urllib.error
import urllib.request

OWNER = "SHUIZHILANLL"
MAIN = f"{OWNER}/eh-jm-heat-harvester"
SHOW = f"{OWNER}/eh-jm-heat-harvester-showcase"


def tok():
    p = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
                       capture_output=True, text=True,
                       cwd=r"C:\Users\UFO\Desktop\wngzhan\eh_stack")
    return [l.split("=", 1)[1] for l in p.stdout.splitlines() if l.startswith("password=")][0]


T = tok()


def api(method, url, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + T)
    req.add_header("Accept", "application/vnd.github+json")
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read()
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        return {"error": e.code, "msg": e.read().decode()[:200]}


# 1) 主仓库恢复公开
r = api("PATCH", f"https://api.github.com/repos/{MAIN}", {"private": False})
print("main private:", r.get("private"), "| visibility:", r.get("visibility"))

# 2) 删除展示仓库
d = api("DELETE", f"https://api.github.com/repos/{SHOW}")
print("delete showcase:", d if d else "204 done")
