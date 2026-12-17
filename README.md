# EH/JM Heat Harvester · 本子元数据与热度数据集

[![License: MIT](https://img.shields.io/badge/code-MIT-blue.svg)](LICENSE)
[![Data: CC BY-NC-SA 4.0](https://img.shields.io/badge/data-CC%20BY--NC--SA%204.0-lightgrey.svg)](DATA_LICENSE.md)
[![rows](https://img.shields.io/badge/rows-767k-brightgreen.svg)](#-数据规模)
[![release](https://img.shields.io/github/v/release/SHUIZHILANLL/eh-jm-heat-harvester?label=data)](https://github.com/SHUIZHILANLL/eh-jm-heat-harvester/releases)

E-Hentai 与 JMComic 两个站点的**元数据 + 热度指标**数据集：画廊/专辑的标题、标签、作者、
页数、评分、收藏数、浏览/点赞/评论、发布时间，以及一套统一的热度打分口径。
**只抓文本元数据与计数指标，不下载图片。**

> 📦 数据下载 → [Releases](https://github.com/SHUIZHILANLL/eh-jm-heat-harvester/releases)
> 📖 字段字典 / 公式 / 局限 → [docs/DATA.md](docs/DATA.md)
> 🔧 采集栈与工程复盘 → [LEARN.md](LEARN.md)

## 数据规模

| 数据集 | 行数 | 列数 | 覆盖 |
|---|---|---|---|
| **E-Hentai 画廊** `eh_gallery.csv` | **477,961** | 16 | 收藏数 386,006 条（81%） |
| **JMComic 专辑** `jm_album.csv` | **289,318** | 14 | 详情（浏览/赞/评论）259,213 条（90%） |
| **E-H 标签统计** `eh_tags.csv` | **50,712** | 8 | 含命名空间 + 中文译名 |
| **JM 标签统计** `jm_tags.csv` | **63,423** | 7 | 中文原生标签 |

时间快照：2026-12-14（JM 全量扫描进行中，数字仍在涨）。

## 下载

| 文件 | 大小 | 说明 |
|---|---|---|
| `eh_gallery.csv.gz` | 62 MB | E-H 画廊全明细（解压 158 MB） |
| `jm_album.csv.gz` | 26 MB | JM 专辑全明细（解压 74 MB） |
| `eh_tags.csv.gz` | 1.3 MB | E-H 标签聚合 |
| `jm_tags.csv.gz` | 1.2 MB | JM 标签聚合 |
| `sample_eh.csv` / `sample_jm.csv` | 0.2 MB | 仓库内 300 行样本，GitHub 可直接预览 |

👉 https://github.com/SHUIZHILANLL/eh-jm-heat-harvester/releases

## 快速上手

```python
import pandas as pd

eh = pd.read_csv("eh_gallery.csv")
eh["posted"] = pd.to_datetime(eh["posted"])

# 收藏数最高的 20 个画廊
eh.nlargest(20, "favs")[["title", "favs", "rating", "pages", "url"]]

# 2025 年发布、页数 > 50 的作品
eh[(eh["posted"].dt.year == 2025) & (eh["pages"] > 50)].head()

# 标签筛选（tags 是 "female:big breasts | language:chinese" 的串）
eh[eh["tags"].str.contains("language:chinese", na=False)]
```

```python
# JM 专辑
jm = pd.read_csv("jm_album.csv")
jm.nlargest(20, "likes")[["name", "authors", "views", "likes", "views"]]

# 标签榜
t = pd.read_csv("jm_tags.csv")
t.head(30)          # 已按 heat 降序
```

> 也可以用 DuckDB 直接查 gz：`SELECT * FROM read_csv_auto('eh_gallery.csv.gz') LIMIT 10`

## 字段速览

**eh_gallery.csv**
`rank, heat, gid, token, title, title_jpn, category, uploader, posted, pages, rating, torrents, favs, tags, thumb, url`

**jm_album.csv**
`rank, heat, album_id, name, authors, tags, category, pages, views, likes, comments, pub_date, cover, url`

**eh_tags.csv**
`rank, namespace, tag, zh, galleries, favs, avg_rating, avg_pages, heat`

**jm_tags.csv**
`rank, tag, albums, views, likes, comments, heat`

完整字典、类型、取值 → **[docs/DATA.md](docs/DATA.md)**

## 热度公式

两站量纲不同（E-H 看 favs/rating，JM 看 views/likes/comments），各自算完**不能直接横比**。

```
# E-H
votes = min(favs,500);  bayes = votes/(votes+200)*rating + 200/(votes+200)*7.0
heat  = (0.55*ln(1+favs*3) + 0.20*(bayes/10)*ln(1+favs+50)
        + 0.15*ln(1+pages) + 0.10*ln(1+torrents*5)) * (1+天数/45)^-1

# JM
heat  = (0.45*ln(1+views) + 0.40*ln(1+likes*8) + 0.15*ln(1+comments*20))
        * (1+天数/90)^-1
```

对数压尾 + 贝叶斯评分 + 时间衰减。跨站统一排名用**站内百分位 → `0.7*max + 0.3*avg`**
（见 `union_build.py`）。

## 仓库结构

```
├── eh_crawler.py       E-H 列表游标 → api.php 批量(25/批) → 详情页 favcount
├── backfill.py         favcount 并行补采（流式早停，读 24% 即断，省 65% 流量）
├── jm_crawler.py       JM 详情（views/likes/comments）
├── jm_full.py          JM 全量扫描：全部标签翻到底（mr/mv/tf 三排序，125 页上限）
├── union_build.py      E-H+JM 合并成「作品」层（标题归一化 + title_jpn + 相似度）
├── union_match2.py     二级匹配：标签译文转繁对齐 + 作者 + 页数 + 标题相似度
├── union_server.py     跨站统一库的 Web/API（搜索/榜单/标签/作者/质量）
├── dashboard.py        统计库 + 监控页（8770）
├── monitor.py          通道巡检、断点续跑、自动重启
├── export.py           CSV 导出（全量）
├── pack_release.py     gzip 打包 → GitHub Release 上传
├── docs/DATA.md        数据字典
├── LEARN.md            工程复盘（实测边界、踩坑）
└── data/               300 行样本 + dataset_stats.json
```

## 采集要点（实测）

| 发现 | 数据 |
|---|---|
| 收藏数在详情页 **24%** 处 | 整页 23,240 B / 3.65s → 读到 `#favcount` 即断 8,192 B / 1.55s，**省 65%** |
| 列表分页必须用游标 | `?page=N` 无效（永远返回最新 25 条），真实分页是 `?next=<gid>` |
| `api.php` 一批 25 条 | 元数据成本 2 请求/25 条，是收藏数的 1/12 |
| E-H 封禁按 IP 累计 | 共享机场 IP 0.33 rps 就封；独享 IP 2.8 rps 无压力；同一 IP 跑 3 小时后 0.6 rps 也会被封 |
| JM 没有限速 | 唯一要防的是搜索接口 `total` 封顶 10,000（= 125 页）；之前只翻 10 页所以“看起来饱和”了 |
| JM 标签全量扫描 | 12 线程 17 条/秒新增，错误 0 |

## 许可

- **代码**：MIT — [LICENSE](LICENSE)
- **数据**：CC BY-NC-SA 4.0 — [DATA_LICENSE.md](DATA_LICENSE.md)

数据来源为两站的公开元数据接口，标题/标签/作者/图片版权归原站点及原作者所有，
本仓库只整理公开的计数指标与文本标签，供研究统计用途。

## Citation

```
SHUIZHILANLL. (2026). EH/JM Heat Harvester — E-Hentai & JMComic metadata and
popularity dataset [Data set]. GitHub.
https://github.com/SHUIZHILANLL/eh-jm-heat-harvester
```
