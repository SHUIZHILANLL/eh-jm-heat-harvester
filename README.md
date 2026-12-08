# EH/JM Heat Harvester

E-Hentai 与 JMComic 的**元数据 + 热度**采集栈。只抓文本元数据与计数指标，不下载图片。

- E-Hentai：画廊元数据（`api.php` 批量）＋ 收藏数（详情页 `#favcount`）
- JMComic：专辑详情（浏览 / 点赞 / 评论三维热度）
- 输出：SQLite + 可搜索的本地 HTML 报表 + 全量 CSV

## 为什么存在

两家站点的"热度"数据都没有现成的全站库：

| 数据 | 现状 |
|---|---|
| E-H 元数据 | GitHub 上有若干 dump（`ccloli/e-hentai-db`、HuggingFace 上的 API dump），但**都不含收藏数** |
| E-H 收藏数 | `api.php` 不返回，只能逐篇抓详情页 → 百万级画廊 = 百万次请求，没人长期维护 |
| JM 热度 | 接口直接给 `views`/`likes`/`comment_count`，但需要按标签深挖才能覆盖 |

本项目把这两条链路都跑通了，并记录了下述实测边界。

## 实测结论（重要）

| 发现 | 数据 |
|---|---|
| 收藏数在详情页 **24%** 处 | 整页 23,240 B / 3.65s → 读到 `#favcount` 即断开 8,192 B / 1.55s，**省 65%** |
| 列表分页必须用游标 | `?page=N` 无效（永远返回最新 25 条）；真实分页是 `?next=<gid>` |
| `api.php` 一批 25 条 | 元数据成本 2 请求/25 条，是收藏数的 1/12 |
| 单 IP 承受能力取决于 IP 是否独享 | 共享机场 IP：0.33 请求/秒即封；独享 AWS IP：2.8 请求/秒无压力 |
| E-H 封禁是累计判定 | 同一批 IP 连续跑 3 小时后，0.6 rps 也会触发 `banned due to an excessive request rate` |
| 封禁通常是短时惩罚 | 实测 10–20 分钟后自动解除，长时间不请求即可恢复 |

结论：**吞吐上限 = 独立出口 IP 数 × 单 IP 安全速率**，与代码优化无关。

## 架构

```
                    ┌── proxy_pool.py ── 节点池（按 /24 去重，封禁自动换段）
采集调度            │
  supervise.py ─────┼── eh_crawler.py ── 列表游标 → api.php 批量 → 详情页 favcount
  batch_crawl.ps1   │
  favcount_batch.ps1└── backfill.py ──── 多端口/多线程补 favcount（流式早停）

JM 侧
  jm_sweep.py ── 标签深挖（分类/榜单重复度高，tag 才有深度）
  jm_crawler.py ─ 专辑详情（views/likes/comments）

输出
  report.py ── 单文件 HTML（搜索/排序/分页/缩略图）
  report_server.py ── 本地服务，页面自动刷新
  export.py ── 全量 CSV
  status.py ── 一行看全部状态
  tag_index.py ── 标签拆表 + 中文翻译 + 热度聚合
```

## 快速开始

```powershell
pip install requests jmcomic
$env:PYTHONUTF8='1'; $env:PYTHONIOENCODING='utf-8'

# 1. 代理（任选其一）
#    a) 本地已有 Clash/mihomo：改 proxy_pool.py 里的 DEF_MIXED / DEF_CTRL
#    b) 用订阅：python sub_import.py --limit 12   生成 clash_run3/config.yaml
python node_probe.py --ban-test        # 测哪些出口能访问 E-H、favcount 是否可读

# 2. 采集
python eh_crawler.py --pages 300 --max-detail 0   # 列表（元数据）
python backfill.py --ports 7892,7893 --threads 3   # 收藏数
python jm_sweep.py --pages 4 --max-tags 120 --detail 2000   # JM 标签深挖 + 详情

# 3. 查看
python report.py --open                # 生成 report.html
python report_server.py --port 8770    # 或起服务，页面自动刷新
python export.py                       # 全量 CSV
python status.py                       # 状态面板
```

### E-H cookie（可选，显著提升配额）

匿名请求是限速的首选目标。登录后配额更高：

```
cookies.txt:  ipb_member_id=<值>; ipb_pass_hash=<值>
```

`grab_cookies.py` 可以从本机 Firefox / Edge / Chrome 自动提取（需要浏览器未运行以解除文件锁）。
`exhentai.org` 还需要 `igneous` 与 `sk`。

## 热度公式

```
E-H: (0.55·log1p(favs×3) + 0.20·贝叶斯(rating)/10·log1p(favs+50)
      + 0.15·log1p(pages) + 0.10·log1p(torrents×5)) × (1 + 天数/45)^-1

JM : (0.45·log1p(views) + 0.40·log1p(likes×8) + 0.15·log1p(comments×20))
      × (1 + 天数/90)^-1
```

贝叶斯评分用于压制"3 票 5.0 分"的虚高；时间半衰让老作品自然退场。
`snapshot` 表每次抓取存一行，两次快照相减即得**真实增量热度**（累计值只能反映历史）。

## 文件清单

| 文件 | 作用 |
|---|---|
| `node_probe.py` | 出口探测：延迟/出口IP/封禁/451/favcount 可读性 |
| `proxy_pool.py` | 节点池：`/24` 去重、封禁冷宫、自动换段 |
| `sub_import.py` | vless/ss 订阅 → mihomo 配置 + 每节点一个监听端口 |
| `grab_cookies.py` | 从本机浏览器提取 E-H cookie |
| `eh_crawler.py` | E-H 采集主程（游标分片、自适应降速） |
| `backfill.py` | favcount 并行补采（流式早停 + 熔断） |
| `tag_index.py` | 标签拆表 + 中文翻译库 + 聚合热度 |
| `jm_crawler.py` | JM 采集（榜单/分类/标签 + 详情） |
| `jm_sweep.py` | JM 标签深挖 |
| `supervise.py` | 常驻自愈循环（列表与 favcount 并行） |
| `report.py` / `report_server.py` | HTML 报表 / 本地服务 |
| `export.py` | 全量 CSV 导出 |
| `status.py` | 状态面板 |
| `daily.py` / `run_daily.ps1` | 每日快照 + 增量报告 |
| `batch_crawl.ps1` / `favcount_batch.ps1` | 低频批处理（计划任务用） |

## 数据表

```sql
-- E-H
gallery(gid, token, title, title_jpn, category, uploader, posted, filecount,
        rating, torrents, favs, tags, detail_ts, raw)
snapshot(gid, ts, favs, rating)          -- 增量热度来源
gallery_tag(gid, ns, tag)                -- 标签关系表
tag_ns(ns, tag, zh)                      -- 中文翻译

-- JM
album(album_id, name, authors, tags, works, actors, category, page_count,
      views, likes, comments, adddate, update_at, pub_date, detail_ts)
snapshot(album_id, ts, views, likes)
jm_tag(album_id, tag)
```

## 注意事项

1. **凭据不要提交**：`cookies.txt`、订阅文件、`clash_run*/` 含账号与节点密钥，已在 `.gitignore`。
2. **限速是硬约束**：E-H 的封禁按 IP 累计，靠加 IP 而不是调参。单机合理产能约 1.5 万条/小时。
3. **标签翻译库**：`db.text.json` 需自行从 [EhTagTranslation](https://github.com/EhTagTranslation/Database/releases) 下载，放同目录后 `python tag_index.py zh`。
4. **只抓元数据**：图片、种子、归档一律不下载；需要图片用 `gallery-dl` 另配。

## 免责

仅用于个人学习与研究用途的元数据统计。请遵守目标站点的使用条款，控制请求频率。
