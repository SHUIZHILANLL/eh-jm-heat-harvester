# -*- coding: utf-8 -*-
"""建一个公开的展示仓库（只有 README），主仓库转私有。"""
import base64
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


def api(method, url, payload=None, raw=False):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + T)
    req.add_header("Accept", "application/vnd.github+json")
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read()
            return json.loads(body) if body and not raw else (body if raw else {})
    except urllib.error.HTTPError as e:
        return {"error": e.code, "msg": e.read().decode()[:200]}


README = """# EH/JM Heat Harvester · 爬虫工程学习项目（展示）

> E-Hentai / JMComic 元数据与热度采集的工程实战记录。

一个从零开始的爬虫练习项目：分页、限流、代理池、断点续跑、跨站数据合并 —— 每个设计决定都带着实测数据。

**代码与数据目前为私有**，这里只做项目展示。如需交流，Issues 留言。

## 做了什么

- **E-Hentai**：列表游标分页（`?page=N` 是假的，得用 `?next=<gid>`）→ `api.php` 批量拿元数据 →
  详情页流式早停读收藏数（整页 24% 处即断，**省 65% 流量**）
- **JMComic**：搜索接口没有限速，但 `total` 封顶 10,000（125 页）→ 写了多线程全标签扫描，
  断点续扫，12 线程 17 条/秒，错误 0
- **反爬对抗**：E-H 按 IP 累计封禁（共享 IP 0.33 rps 就封 / 独享 2.8 rps 无压力）；
  代理池按 `/24` 去重（33 节点 → 18 个独立 IP → 13 个 /24）；mihomo `listeners` 每端口钉一个节点
- **数据工程**：SQLite WAL + 快照；跨站合并 17,384 条（标题归一化 + title_jpn + 标签译文对齐 + 作者/页数）
- **长期运行**：6 个进程 + Windows 计划任务无窗口保活 + 单实例文件锁 + 心跳

## 数据规模

| 数据集 | 行数 |
|---|---|
| E-Hentai 画廊 | 477,961 |
| JMComic 专辑 | 289,318 |
| 标签（统一简体中文） | 97,232 |

## 核心实测

```
收藏数位置：整页 23,240 B / 3.65s → 读到 8,192 B / 1.55s 就断 → 省 65%
列表分页：   ?page=0/5/8 返回同一批 25 条 → 必须 ?next=
api.php：    1 次请求 25 条元数据，是详情页成本的 1/12
JM 全量：    12 线程，17 条/秒新增专辑，错误 0
```

## 标签

`crawler` · `web-scraping` · `rate-limiting` · `anti-ban` · `sqlite` · `python`
"""

# 1) 建展示仓库
r = api("POST", "https://api.github.com/user/repos", {
    "name": "eh-jm-heat-harvester-showcase",
    "description": "爬虫工程学习项目展示（E-Hentai / JMComic 元数据与热度）— 代码与数据私有",
    "private": False,
    "has_issues": True,
    "has_wiki": False,
    "auto_init": False,
})
print("create:", r.get("full_name") or r)

# 2) 写 README（若仓库已存在会 422，忽略）
if "full_name" in r or r.get("error") == 422:
    b64 = base64.b64encode(README.encode()).decode()
    res = api("PUT", f"https://api.github.com/repos/{SHOW}/contents/README.md", {
        "message": "docs: 项目展示 README",
        "content": b64,
    })
    print("readme:", "ok" if "content" in res else res)

# 3) 主仓库转私有
p = api("PATCH", f"https://api.github.com/repos/{MAIN}", {"private": True})
print("main private:", p.get("private"), "| visibility:", p.get("visibility"))

# 4) 展示仓库补充 topics
t = api("PUT", f"https://api.github.com/repos/{SHOW}/topics",
        {"names": ["crawler", "web-scraping", "python", "learning", "rate-limiting",
                   "e-hentai", "jmcomic", "showcase"]})
print("topics:", t.get("names") or t)
