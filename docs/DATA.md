# 数据集说明 · Dataset Documentation

> 两个站点的**元数据 + 热度指标**快照。不含图片、种子、压缩包。
>
> 目标读者：想用这些数据做榜单、推荐、题材分析、LLM 训练语料统计的人。

---

## 1. 下载

所有正式数据都在 GitHub Release 里（仓库里只放样本）：

**https://github.com/SHUIZHILANLL/eh-jm-heat-harvester/releases**

| 附件 | 解压后 | 大小 | 说明 |
|---|---|---|---|
| `eh_gallery.csv.gz` | `eh_gallery.csv` | 62 MB → 198 MB | E-H 画廊全明细，一行一个画廊 |
| `jm_album.csv.gz` | `jm_album.csv` | 26 MB → 81 MB | JM 专辑全明细，一行一个专辑 |
| `eh_tags.csv.gz` | `eh_tags.csv` | 1.1 MB | E-H 标签统计（50,712 个） |
| `jm_tags.csv.gz` | `jm_tags.csv` | 1.1 MB | JM 标签统计（63,423 个） |

解压：

```bash
gzip -d *.gz                 # macOS / Linux / Git Bash
# Windows 用 7-Zip 右键解压
```

`data/` 目录下的 `sample_eh.csv`、`sample_jm.csv` 是从全量里抽的 300 行样本（前 150 + 等距 150），可以直接在 GitHub 上预览列结构。

---

## 2. 数据规模（生成时的快照）

```json
{
  "ehentai": { "galleries": 477961, "with_favcount": 386006, "tags": 50712 },
  "jmcomic": { "albums": 289318, "with_detail": 259213, "tags": 63423 }
}
```

完整数字见 [`data/dataset_stats.json`](data/dataset_stats.json)（含 TOP 标签）。

---

## 3. 字段字典

### 3.1 `eh_gallery.csv` — E-H 画廊

| 列 | 类型 | 说明 |
|---|---|---|
| `rank` | int | 按 `heat` 降序的名次（1 = 最热） |
| `heat` | float | 热度分，公式见 §4.1 |
| `gid` | int | E-H 画廊 ID（唯一） |
| `token` | str | 访问令牌，拼 URL 用 |
| `title` | str | 英文/罗马字标题 |
| `title_jpn` | str | 日文原名 |
| `category` | str | 分类：`Doujinshi` / `Manga` / `Artist CG` / `Game CG` / `Image Set` / `Western` / `Non-H` / `Cosplay` / `Misc` |
| `uploader` | str | 上传者 |
| `posted` | str | 发布时间 `YYYY-MM-DD HH:MM` |
| `pages` | int | 页数 |
| `rating` | float | 评分 0–5（`rating_label` 原值） |
| `torrents` | int | 种子数 |
| `favs` | int | **收藏数**（E-H 不通过 API 返回，逐页抓取；缺失行为 0） |
| `tags` | str | 标签串，`\|` 分隔，形如 `female:big breasts \| language:chinese \| artist:xxx` |
| `thumb` | str | 缩略图 URL（见 §5 覆盖率） |
| `url` | str | 画廊链接 `https://e-hentai.org/g/<gid>/<token>/` |

### 3.2 `jm_album.csv` — JM 专辑

| 列 | 类型 | 说明 |
|---|---|---|
| `rank` | int | 按 `heat` 降序名次 |
| `heat` | float | 热度分，见 §4.2 |
| `album_id` | int | JM 专辑 ID（唯一） |
| `name` | str | 标题（中文/日文混排） |
| `authors` | str | 作者/社团，逗号分隔 |
| `tags` | str | 标签，`\|` 分隔（中文原生） |
| `category` | str | 分类（大部分为空，JM 的 category 是字典结构，未标准化入库） |
| `pages` | int | 页数 |
| `views` | int | 浏览量 |
| `likes` | int | 点赞数 |
| `comments` | int | 评论数 |
| `pub_date` | str | 发布日期 `YYYY-MM-DD` |
| `cover` | str | 封面 URL，`https://cdn-msp.jmapiproxy3.cc/media/albums/<id>_3x4.jpg` |
| `url` | str | `https://18comic.vip/album/<album_id>/` |

### 3.3 `eh_tags.csv`

| 列 | 说明 |
|---|---|
| `rank` | 按 `heat` 降序 |
| `namespace` | E-H 标签命名空间：`female` / `male` / `artist` / `character` / `parody` / `language` / `group` / `other` / `mixed` / `location` / `cosplayer` |
| `tag` | 标签英文名 |
| `zh` | 中文译名（来自 EhTagTranslation） |
| `galleries` | 含该标签的画廊数 |
| `favs` | 这些画廊的收藏数合计 |
| `avg_rating` | 均分 |
| `avg_pages` | 平均页数 |
| `heat` | 标签热度 = 关联画廊 heat 之和 |

### 3.4 `jm_tags.csv`

| 列 | 说明 |
|---|---|
| `rank` | 按 `heat` 降序 |
| `tag` | 标签（中文） |
| `albums` | 专辑数 |
| `views` / `likes` / `comments` | 合计 |
| `heat` | 标签热度 |

---

## 4. 热度公式

两个站点的量纲不同（E-H 是 favs/rating，JM 是 views/likes/comments），各自归一后**不能直接横比**。

```
# E-H
votes  = min(favs, 500)
bayes  = votes/(votes+200)*rating + 200/(votes+200)*7.0     # 贝叶斯评分
base   = 0.55*ln(1+favs*3) + 0.20*(bayes/10)*ln(1+favs+50)
       + 0.15*ln(1+pages)  + 0.10*ln(1+torrents*5)
heat   = base * (1 + 发布天数/45)^-1

# JM
base = 0.45*ln(1+views) + 0.40*ln(1+likes*8) + 0.15*ln(1+comments*20)
heat = base * (1 + 发布天数/90)^-1
```

设计要点：对数压缩尾部、贝叶斯评分压制小样本高分的虚高、时间衰减让老作品退场。

跨站统一排名（如果有需要）见仓库 `union_build.py`：**各站内先算百分位，再 `0.7*max + 0.3*avg` 合并**。

---

## 5. 已知局限

1. **E-H 覆盖率不是全站**。E-H 的 `gallery` 表 477,961 条，估计全站 88 万条左右，覆盖率约 43%。原因是 E-H 按 IP 限速（收藏数只能逐页抓），吞吐上限 = 出口 IP 数 × 单 IP 安全速率。
2. **E-H 缩略图只覆盖约 3%**（11,948 条）。E-H 缩略图 URL 带随机串，不能拼，必须调 `api.php`；接口配额紧。JM 封面 100% 可用（URL 可拼）。
3. **E-H `favs` 缺失行为 0**，不是真实 0。筛选时用 `favs > 0`。
4. **JM 的 `category` 大多为空**：JM 分类是字典结构，未规范化。
5. **JM 数据在持续增长**：`jm_full.py` 正在按标签全量扫描（每标签翻到底，最多 125 页），每次快照数目会变。
6. **标题跨站差异大**：E-H 多为英文/罗马字，JM 为中文/日文，直接按标题匹配率低（4,867 / 48 万）；仓库里的 `union_match2.py` 用标签译文对齐 + 作者 + 页数 + 标题相似度做二级匹配，合并率约 2.4%。

---

## 6. 复现 / 更新

```powershell
# 依赖
pip install requests jmcomic
# 可选：标签中文翻译（EhTagTranslation）
#   下载 db.text.json 放仓库根目录
$env:PYTHONUTF8='1'; $env:PYTHONIOENCODING='utf-8'

# 1) 采集（需要自备代理/出口；E-H 需要 cookie，见 README）
python eh_crawler.py --pages 300 --max-detail 0
python backfill.py --ports 7892,7893 --threads 3
python jm_full.py --threads 12

# 2) 导出
python stats.py
python export.py
python pack_release.py
python upload_release.py       # 需要 GitHub token

# 3) 重建统一库（可选）
python union_build.py
python union_match2.py
```

采集节奏：`monitor.py` 每 30 秒巡检通道并自动重启；`keepalive.py` 每 5 分钟保活（计划任务 `eh_keepalive`，用 `pythonw.exe` 无窗口运行）。

---

## 7. License

- **代码**：MIT，见 [LICENSE](LICENSE)
- **数据**：CC BY-NC-SA 4.0，见 [DATA_LICENSE.md](DATA_LICENSE.md)

数据来自 E-Hentai 与 JMComic 的公开元数据接口，**不是原创内容**——版权归原站点及原作者所有；本仓库只整理了公开的计数指标与文本标签，供研究/统计用途。
