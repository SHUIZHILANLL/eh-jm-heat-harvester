# EH/JM Heat Harvester · 爬虫工程学习仓库

[![License: MIT](https://img.shields.io/badge/code-MIT-blue.svg)](LICENSE)
[![Data: CC BY-NC-SA 4.0](https://img.shields.io/badge/data-CC%20BY--NC--SA%204.0-lightgrey.svg)](DATA_LICENSE.md)
[![python](https://img.shields.io/badge/python-3.12-blue.svg)](#)
[![docs](https://img.shields.io/badge/笔记-LEARN.md-orange.svg)](LEARN.md)

一个**从零开始**的爬虫练习项目：把 E-Hentai 和 JMComic 两个站点的
**元数据 + 热度指标**采下来，一路踩坑、测边界、改架构。

> 这里不是「拿去就用的爬虫工具」，而是一份**可以照着学、跟着踩的工程笔记**：
> 每个设计决定背后都有实测数据，每个坑都写了怎么发现的、为什么这么修。

**数据是副产物** —— 867k 行的数据集放在 [Releases](https://github.com/SHUIZHILANLL/eh-jm-heat-harvester/releases)，
字段说明见 [docs/DATA.md](docs/DATA.md)，但本仓库的主线是**爬虫本身**。

---

## 你会学到什么

| 主题 | 这个仓库里的真实案例 |
|---|---|
| **反直觉的分页** | E-H 列表 `?page=N` 是假的（永远返回最新 25 条）→ 必须用 `?next=<gid>` 游标 |
| **不该下的字节别下** | 收藏数在详情页 24% 处 → `stream=True` 读到 `#favcount` 就断开，**省 65%** 流量 |
| **批量接口的性价比** | `api.php` 一次 25 条元数据，是详情页的 **1/12** 成本 → 先批量、再补关键字段 |
| **限流不是“每秒 N 次”** | E-H 是 **按 IP 累计**的：共享机场 IP 0.33 rps 就被封，独享 AWS IP 2.8 rps 无压力；同一个 IP 连跑 3 小时后 0.6 rps 也会封 |
| **代理池要按 /24 去重** | 33 个节点只有 18 个独立 IP、13 个独立 /24；换节点 ≠ 换 IP |
| **一个进程开 N 个口** | mihomo `listeners` 每个端口钉死一个节点 → 多路并发但出口可审计 |
| **封禁的代价** | E-H 封禁 10–20 分钟自动解，硬撑只会刷新惩罚 → 停了等、别硬扛 |
| **多线程写 SQLite** | `journal_mode=WAL` 必须在主线程开；`busy_timeout=60s`；`pending()` 这类小函数不加就会 `database is locked` |
| **失败的记录别标成成功** | 被封页面解析不到 favcount，却被标了 `detail_ts` → 48,442 条永久丢失，后来才回补 |
| **JM 没有限速但有上限** | 搜索 `total` 封顶 **10,000**（125 页）。只翻 10 页就以为“扫完了”，其实是假饱和 |
| **断点续扫** | 36,000 个标签任务，重启后从 `jm_done(tag, ord)` 表跳过已完成 |
| **跨站数据合并** | E-H 英文标签 vs JM 繁体中文标签 → OpenCC 繁转简 + 中文译文对齐 + 作者/页数/标题相似度，合并 17,384 条 |
| **热度怎么算才不虚** | 对数压尾 + 贝叶斯评分 + 时间衰减；跨站用「站内百分位」归一后再合并 |
| **长期自动跑** | 6 个 Python 进程 + Windows 计划任务（`pythonw.exe` 无窗口）+ 单实例文件锁 + 心跳/pid 保活 |

---

## 核心数字（实测，不是理论值）

```
收藏数位置：整页 23,240 B / 3.65s → 读到 8,192 B / 1.55s 就断 → 省 65%
列表分页：   ?page=0/5/8 返回同一批 25 条（gid 完全一致）→ 必须 ?next=
api.php：    1 次请求 25 条完整元数据，是收藏数详情页成本的 1/12
IP 承受力：  共享机场 0.33 req/s 就封，独享 AWS 2.8 req/s OK
代理池：     33 节点 → 18 独立 IP → 13 个 /24
JM 搜索：    total 封顶 10000 → 每标签最多 125 页（80 条/页）
JM 全量：    12 线程，17 条/秒新增专辑，错误 0
```

完整复盘（含代码片段、踩坑过程、以及 12 个坑的清单）→ **[LEARN.md](LEARN.md)**

---

## 架构

```
                     ┌─ proxy_pool.py ─ mihomo 多监听端口（每口一个节点，/24 去重）
采集层                │
  eh_crawler.py ─────┼─ 列表游标(?next) → api.php 批量(25/条) → 详情页 favcount(流式早停)
  backfill.py ───────┴─ 多线程补 favcount（自适应降速 / 熔断 / 端口级拉黑）
  jm_crawler.py ─────── 专辑详情（views / likes / comments）
  jm_full.py ────────── 全标签翻到底（mr/mv/tf 三排序，断点续扫 jm_done）

调度/监控
  monitor.py ── 每 30s 巡检、重启挂掉的通道、统计库刷新、端口探活
  keepalive.py ─ 每 5 分钟保活（计划任务 eh_keepalive，pythonw 无窗口）

数据层
  eh.db / jm.db ── SQLite（WAL）+ snapshot + 标签拆表 + 中文译文
  union_build.py ── E-H + JM 合并成「作品」层（标题归一化 + title_jpn + 相似度）
  union_match2.py ─ 二级匹配（标签译文转繁对齐 + 作者 + 页数 + 标题 + 数字冲突拦截）
  stats.py ── 聚合统计表（标签/分类/作者/趋势）
  union_server.py (8780) / dashboard.py (8770) ── 搜索/榜单/监控页面
  export.py / pack_release.py / upload_release.py ── CSV → gzip → GitHub Release
```

## 代码地图（按学习顺序读）

| # | 文件 | 学什么 |
|---|---|---|
| 1 | `eh_crawler.py` | 游标分页、`api.php` 批处理、`NeedBackoff` 捕获、自适应降速 |
| 2 | `backfill.py` | 流式早停、多线程、端口级拉黑、熔断 |
| 3 | `proxy_pool.py` | 节点池、`/24` 去重、mihomo API 控制 |
| 4 | `node_probe.py` | 测出口 IP / 延迟 / 封禁 / 451 / favcount 可读性 |
| 5 | `jm_crawler.py` / `jm_full.py` | JM API、全标签扫描、断点续扫 |
| 6 | `monitor.py` / `keepalive.py` | 进程管理、单实例锁、心跳、自动重启 |
| 7 | `union_build.py` → `union_match2.py` | 跨站数据合并与匹配（数据工程） |
| 8 | `union_server.py` / `dashboard.py` | 搜索、榜单、监控页面（SQLite + 原生 HTTP） |
| 9 | `stats.py` / `export.py` | 聚合指标、热度公式、导出 |
| 10 | [`LEARN.md`](LEARN.md) | **全部复盘：问题、实测、代码、12 个坑** |

## 快速开始（最小可跑）

```bash
pip install requests jmcomic opencc-python-reimplemented
export PYTHONUTF8=1

# JM：不需要代理，直接跑
python jm_crawler.py --detail 200 --workers 8
python jm_full.py --threads 12 --limit-tags 50      # 先小规模试

# E-H：需要代理出口（本地 mihomo/Clash 监听 7890），可选 cookie
python node_probe.py --ban-test                      # 先测哪个出口能用
python eh_crawler.py --pages 50 --max-detail 0
python backfill.py --ports 7890 --threads 2 --rps 1.2
```

> E-H 的 cookie 放同目录 `cookies.txt`（`ipb_member_id=...; ipb_pass_hash=...`），
> 登录后配额更高。`grab_cookies.py` 可从本机浏览器提取。
> 代理配置见 `clash_run.ps1` / `sub_import.py`，默认分组名 `PROXY`（按自家订阅改 `EH_PROXY_GROUP`）。

## 数据（副产物）

| 数据集 | 行数 | 看什么 |
|---|---|---|
| `eh_gallery.csv` | 575,011 | E-H 画廊：标题/标签/评分/收藏数/页数/热度 |
| `jm_album.csv` | 292,458 | JM 专辑：标题/作者/标签/浏览/点赞/评论/热度 |
| `eh_tags.csv` / `jm_tags.csv` | 54,034 / 69,641 | 标签聚合（中文统一） |

下载 → **[Releases](https://github.com/SHUIZHILANLL/eh-jm-heat-harvester/releases)** ·
字段字典 → **[docs/DATA.md](docs/DATA.md)** · 仓库内 `data/` 有 300 行样本。

热度公式（各有各的口径，跨站不可直接横比）：

```
E-H: (0.55·ln(1+favs·3) + 0.20·(bayes/10)·ln(1+favs+50)
     + 0.15·ln(1+pages) + 0.10·ln(1+torrents·5)) × (1+天数/45)^-1
JM : (0.45·ln(1+views) + 0.40·ln(1+likes·8) + 0.15·ln(1+comments·20))
     × (1+天数/90)^-1
```

## 许可

- 代码 **MIT** — [LICENSE](LICENSE)
- 数据 **CC BY-NC-SA 4.0** — [DATA_LICENSE.md](DATA_LICENSE.md)

仅用于学习与研究。请遵守目标站点的使用条款并控制请求频率。
