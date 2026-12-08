# -*- coding: utf-8 -*-
"""
本地可视化报表：把 eh.db 里的数据生成一个单文件 HTML，双击就能看。

用法：
    python report.py                 # 生成 report.html 并打印终端摘要
    python report.py --open          # 生成后自动用浏览器打开
    python report.py --top 100       # 榜单条数
"""
import argparse
import datetime
import html
import ast
import json
import os
import sqlite3
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "eh.db")
OUT = os.path.join(HERE, "report.html")

sys.path.insert(0, HERE)
from eh_crawler import heat  # noqa: E402

JM_DB = os.path.join(HERE, "jm.db")


def jm_section(top=2000):
    """JM 部分：views/likes/comments 三维热度"""
    if not os.path.exists(JM_DB):
        return "", ""
    try:
        from jm_crawler import heat as jm_heat
        jcon = sqlite3.connect(JM_DB)
        jcon.row_factory = sqlite3.Row
        rows = jcon.execute(
            "SELECT album_id,name,authors,tags,category,page_count,views,likes,comments,pub_date "
            "FROM album WHERE views>0").fetchall()
        tot = jcon.execute("SELECT COUNT(*) FROM album").fetchone()[0]
        withv = jcon.execute("SELECT COUNT(*) FROM album WHERE views>0").fetchone()[0]
        tags = jcon.execute(
            """SELECT t.tag, COUNT(*) n, SUM(a.views) v, SUM(a.likes) l
               FROM jm_tag t JOIN album a ON a.album_id=t.album_id
               GROUP BY t.tag ORDER BY SUM(a.likes) DESC LIMIT 24""").fetchall()
        snaps = jcon.execute("SELECT COUNT(*) FROM snapshot").fetchone()[0]
    except Exception:
        return "", ""

    scored = sorted(((jm_heat(r["views"] or 0, r["likes"] or 0, r["comments"] or 0,
                             r["pub_date"]), r) for r in rows),
                    key=lambda x: x[0], reverse=True)[:top]

    kpi = (f"<div class='kpi'><b>{tot:,}</b><span>JM 专辑</span></div>"
           f"<div class='kpi'><b>{withv:,}</b><span>JM 有浏览量</span></div>"
           f"<div class='kpi'><b>{snaps:,}</b><span>JM 快照</span></div>")

    trs = []
    for i, (h, r) in enumerate(scored, 1):
        tagl = [t for t in (r["tags"] or "").split(" | ") if t][:5]
        taghtml = "".join(f"<span class='tag'>{html.escape(t)}</span>" for t in tagl)
        cover = ("<img class='th' loading='lazy' "
                 "src='https://cdn-msp.jmapiproxy3.cc"
                 f"/media/albums/{r['album_id']}_3x4.jpg' "
                 "onerror=\"this.style.visibility='hidden'\">")
        trs.append(f"""<tr><td class='rank'>{i}</td>
          <td>{cover}</td>
          <td class='num hi'>{h:.2f}</td>
          <td class='num'>{r['views'] or 0:,}</td>
          <td class='num'>{r['likes'] or 0:,}</td>
          <td class='num'>{r['comments'] or 0:,}</td>
          <td class='num'>{r['page_count'] or 0}</td>
          <td>{html.escape(r['category'] or '')}</td>
          <td class='ttl' title='{html.escape(r['name'] or '')}'>
            <a href='https://18comic.vip/album/{r['album_id']}/' target='_blank'>{html.escape(r['name'] or '')}</a></td>
          <td class='ttl'>{html.escape(r['authors'] or '')}</td>
          <td class='ttl'>{taghtml}</td></tr>""")

    ttrs = []
    for tag, n, v, l in tags:
        ttrs.append(f"<tr><td><span class='tag'>{html.escape(tag)}</span></td>"
                    f"<td class='num'>{n}</td><td class='num'>{v or 0:,}</td>"
                    f"<td class='num'>{l or 0:,}</td></tr>")

    block = f"""<h2>JMComic 热度 TOP {len(scored)}（浏览 / 点赞 / 评论 三维）</h2>
<table class="grid"><thead><tr><th>#</th><th></th><th>热度</th><th>浏览</th><th>点赞</th><th>评论</th><th>页数</th>
<th>分类</th><th>标题（点开原站）</th><th>作者</th><th>标签</th></tr></thead>
<tbody>{''.join(trs)}</tbody></table>

<h2>JM 标签热度（按点赞合计）</h2>
<table><thead><tr><th>标签</th><th>专辑数</th><th>浏览合计</th><th>点赞合计</th></tr></thead>
<tbody>{''.join(ttrs)}</tbody></table>"""
    return kpi, block

JS = r"""<script>
(function(){
  const PAGE = 100;
  document.querySelectorAll('table.grid').forEach(function(tbl){
    const rows = Array.from(tbl.tBodies[0].rows);
    if (rows.length <= 0) return;
    let page = 0, dir = {}, filtered = rows.slice();

    // 工具条
    const bar = document.createElement('div');
    bar.style.cssText = 'margin:8px 28px;display:flex;gap:10px;align-items:center;flex-wrap:wrap';
    const inp = document.createElement('input');
    inp.placeholder = '搜索标题 / 标签 / 数字…';
    inp.style.cssText = 'flex:1;min-width:220px;background:#161b26;border:1px solid #2a3348;color:#e6e6e6;border-radius:8px;padding:7px 11px;font-size:13px';
    const info = document.createElement('span');
    info.style.cssText = 'color:#8b93a7;font-size:12px';
    const prev = document.createElement('button'), next = document.createElement('button');
    [prev,next].forEach(function(b){ b.style.cssText='background:#1c2333;border:1px solid #2a3348;color:#9fb3ff;border-radius:7px;padding:6px 12px;cursor:pointer;font-size:12px'; });
    prev.textContent='上一页'; next.textContent='下一页';
    bar.append(inp, prev, info, next);
    tbl.parentNode.insertBefore(bar, tbl);

    function render(){
      rows.forEach(function(r){ r.style.display='none'; });
      const start = page*PAGE;
      filtered.slice(start, start+PAGE).forEach(function(r){ r.style.display=''; });
      info.textContent = filtered.length + ' 条 · 第 ' + (page+1) + '/' + Math.max(1,Math.ceil(filtered.length/PAGE)) + ' 页';
    }
    function apply(){
      const q = inp.value.trim().toLowerCase();
      filtered = rows.filter(function(r){ return !q || r.textContent.toLowerCase().includes(q); });
      page = 0; render();
    }
    inp.addEventListener('input', apply);
    prev.onclick = function(){ if(page>0){ page--; render(); } };
    next.onclick = function(){ if((page+1)*PAGE < filtered.length){ page++; render(); } };

    // 点击表头排序
    Array.from(tbl.tHead.rows[0].cells).forEach(function(th, idx){
      th.style.cursor='pointer';
      th.title='点击排序';
      th.onclick = function(){
        dir[idx] = !dir[idx];
        const num = function(r){
          const t = r.cells[idx] ? r.cells[idx].textContent.replace(/[^0-9.\-]/g,'') : '';
          const v = parseFloat(t); return isNaN(v) ? -1 : v;
        };
        filtered.sort(function(a,b){
          const x = num(a), y = num(b);
          return dir[idx] ? y-x : x-y;
        });
        page = 0; render();
      };
    });
    render();
  });
})();
</script>"""

CSS = """
*{box-sizing:border-box}
body{margin:0;background:#0f1115;color:#e6e6e6;font:14px/1.6 -apple-system,"Segoe UI",
 "Microsoft YaHei",sans-serif}
header{padding:22px 28px;background:linear-gradient(135deg,#1a1f2b,#141821);border-bottom:1px solid #262c3a}
h1{margin:0 0 6px;font-size:20px;font-weight:600}
h2{margin:34px 28px 12px;font-size:16px;color:#9fb3ff;font-weight:600}
.sub{color:#8b93a7;font-size:12px}
.kpis{display:flex;gap:14px;flex-wrap:wrap;padding:18px 28px 4px}
.kpi{background:#161b26;border:1px solid #232a38;border-radius:10px;padding:12px 16px;min-width:130px}
.kpi b{display:block;font-size:22px;color:#7ee2b8;font-weight:600}
.kpi span{color:#8b93a7;font-size:12px}
table{width:calc(100% - 56px);margin:0 28px 8px;border-collapse:collapse;font-size:13px}
th,td{padding:7px 9px;border-bottom:1px solid #1e2532;text-align:left;vertical-align:top}
th{color:#8b93a7;font-weight:500;position:sticky;top:0;background:#12161f;font-size:12px}
tr:hover td{background:#151b26}
.num{text-align:right;font-variant-numeric:tabular-nums}
.rank{color:#5f6b82;width:36px}
.ttl{max-width:560px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.tag{display:inline-block;background:#1c2333;border:1px solid #2a3348;border-radius:5px;
 padding:1px 6px;margin:1px 3px 1px 0;font-size:11px;color:#9fb3ff;white-space:nowrap}
.tag em{color:#6f7a90;font-style:normal}
.hi{color:#7ee2b8}
.warn{color:#ffb86b}
img.th{width:56px;height:56px;object-fit:cover;border-radius:6px;background:#1c2333}
a{color:#7ea6ff;text-decoration:none}
footer{color:#5f6b82;font-size:12px;padding:26px 28px 40px}
"""


def q(con, sql, args=()):
    return con.execute(sql, args).fetchall()


def parse_thumb(raw):
    """raw 存的是 Python dict repr（str(g)[:4000]），用 literal_eval 还原"""
    try:
        d = ast.literal_eval(raw) if raw else {}
        return (d.get("thumb") or "") if isinstance(d, dict) else ""
    except Exception:
        return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--top", type=int, default=3000)
    ap.add_argument("--open", action="store_true")
    ap.add_argument("--site", default="both", choices=["both","eh","jm"], help="只出某一站")
    a = ap.parse_args()

    con = sqlite3.connect(a.db)
    con.row_factory = sqlite3.Row
    now = datetime.datetime.now()

    total = q(con, "SELECT COUNT(*) c FROM gallery")[0]["c"]
    withfav = q(con, "SELECT COUNT(*) c FROM gallery WHERE favs>0")[0]["c"]
    snaps = q(con, "SELECT COUNT(*) c FROM snapshot")[0]["c"]
    try:
        taglinks = q(con, "SELECT COUNT(*) c FROM gallery_tag")[0]["c"]
        tagcnt = q(con, "SELECT COUNT(DISTINCT ns||':'||tag) c FROM gallery_tag")[0]["c"]
    except sqlite3.OperationalError:
        taglinks = tagcnt = 0

    # --- 画廊热度 ---
    rows = q(con, "SELECT gid,title,token,category,posted,filecount,rating,torrents,favs,tags,raw "
                  "FROM gallery")
    scored = []
    for r in rows:
        h = heat(r["favs"] or 0, r["rating"] or 0, r["filecount"] or 0,
                 r["torrents"] or 0, r["posted"] or 0)
        scored.append((h, r))
    scored.sort(key=lambda x: x[0], reverse=True)

    g_rows = []
    for i, (h, r) in enumerate(scored[:a.top], 1):
        tags = [t for t in (r["tags"] or "").split(" | ") if t][:6]
        taghtml = "".join(
            f"<span class='tag'><em>{html.escape(t.split(':')[0])}</em> {html.escape(t.split(':',1)[1]) if ':' in t else ''}</span>"
            for t in tags)
        dt = datetime.datetime.fromtimestamp(r["posted"] or 0).strftime("%Y-%m-%d")
        thumb = parse_thumb(r["raw"])
        img = f"<img class='th' loading='lazy' src='{html.escape(thumb)}' onerror=\"this.style.visibility='hidden'\">" if thumb else ""
        g_rows.append(f"""<tr>
          <td class='rank'>{i}</td><td>{img}</td>
          <td class='num hi'>{h:.2f}</td>
          <td class='num'>{r['favs'] or 0}</td>
          <td class='num'>{r['rating'] or 0:.2f}</td>
          <td class='num'>{r['filecount'] or 0}</td>
          <td>{html.escape(r['category'] or '')}</td>
          <td>{dt}</td>
          <td class='ttl' title='{html.escape(r['title'] or '')}'>
            <a href='https://e-hentai.org/g/{r['gid']}/{r['token']}/' target='_blank'>{html.escape(r['title'] or '')}</a>
          </td>
          <td class='ttl'>{taghtml}</td></tr>""")

    # --- 标签热度 ---
    tag_rows = []
    if taglinks:
        agg = {}
        for gid, favs, rating, fc, tr, posted in q(
                con, "SELECT gid,favs,rating,filecount,torrents,posted FROM gallery"):
            pass
        hmap = {r["gid"]: heat(r["favs"] or 0, r["rating"] or 0, r["filecount"] or 0,
                               r["torrents"] or 0, r["posted"] or 0) for r in rows}
        for r in q(con, "SELECT ns,tag,gid FROM gallery_tag"):
            e = agg.setdefault((r["ns"], r["tag"]), [0, 0, 0.0])
            e[0] += 1
            e[1] += 0
            e[2] += hmap.get(r["gid"], 0)
        favmap = {r["gid"]: (r["favs"] or 0) for r in rows}
        for r in q(con, "SELECT ns,tag,gid FROM gallery_tag"):
            agg[(r["ns"], r["tag"])][1] += favmap.get(r["gid"], 0)
        items = sorted(agg.items(), key=lambda kv: kv[1][2], reverse=True)[:a.top]
        for i, ((ns, tag), (n, fav, hs)) in enumerate(items, 1):
            zh = q(con, "SELECT zh FROM tag_ns WHERE ns=? AND tag=?", (ns, tag))
            zhs = zh[0]["zh"] if zh else ""
            tag_rows.append(f"<tr><td class='rank'>{i}</td>"
                            f"<td><span class='tag'><em>{html.escape(ns)}</em> {html.escape(tag)}</span></td>"
                            f"<td>{html.escape(zhs)}</td>"
                            f"<td class='num'>{n}</td><td class='num'>{fav}</td>"
                            f"<td class='num hi'>{hs:.1f}</td></tr>")

    # --- 增量 ---
    delta_rows = []
    try:
        d = q(con, """
            WITH s AS (SELECT gid,ts,favs,ROW_NUMBER() OVER (PARTITION BY gid ORDER BY ts DESC) rn
                       FROM snapshot)
            SELECT a.gid,g.title,a.favs nf,b.favs of_,a.ts nt,b.ts ot
            FROM s a JOIN s b ON a.gid=b.gid AND a.rn=1 AND b.rn=2
            JOIN gallery g ON g.gid=a.gid WHERE a.ts>b.ts""")
        mv = []
        for r in d:
            dth = (r["nt"] - r["ot"]) / 3600.0
            if dth <= 0:
                continue
            mv.append(((r["nf"] - r["of_"]) / (dth / 24.0), r["nf"] - r["of_"], r["gid"],
                       r["title"] or "", r["nf"], dth))
        mv.sort(reverse=True)
        for i, (pd, dd, gid, title, nf, dth) in enumerate(mv[:30], 1):
            delta_rows.append(f"<tr><td class='rank'>{i}</td>"
                              f"<td class='num hi'>+{pd:.1f}</td><td class='num'>+{dd}</td>"
                              f"<td class='num'>{nf}</td><td class='num'>{dth:.1f}h</td>"
                              f"<td class='ttl'>{gid} {html.escape(title[:70])}</td></tr>")
    except sqlite3.OperationalError:
        pass

    jm_kpi, jm_block = jm_section(max(1, a.top))

    # E-H 自己的区块（与 JM 完全分开记录/展示）
    eh_block = f"""<h2>E-Hentai 画廊热度 TOP {min(a.top, len(scored))}</h2>
<table class="grid"><thead><tr><th>#</th><th></th><th>热度</th><th>收藏</th><th>评分</th><th>页数</th>
<th>分类</th><th>发布</th><th>标题（点开原站）</th><th>标签</th></tr></thead>
<tbody>{''.join(g_rows) or "<tr><td colspan=10>还没有数据</td></tr>"}</tbody></table>

<h2>E-Hentai 标签热度 TOP {len(tag_rows)}</h2>
<table class="grid"><thead><tr><th>#</th><th>标签</th><th>中文</th><th>画廊数</th><th>合计收藏</th>
<th>热度</th></tr></thead><tbody>{''.join(tag_rows) or "<tr><td colspan=6>没有标签数据，先跑 python tag_index.py build</td></tr>"}</tbody></table>"""

    eh_kpi = (f"<div class='kpi'><b>{total:,}</b><span>E-H 画廊</span></div>"
              f"<div class='kpi'><b>{withfav:,}</b><span>有收藏数 ({withfav*100//max(1,total)}%)</span></div>"
              f"<div class='kpi'><b>{tagcnt:,}</b><span>E-H 标签</span></div>"
              f"<div class='kpi'><b>{taglinks:,}</b><span>标签关联</span></div>"
              f"<div class='kpi'><b>{snaps:,}</b><span>E-H 快照</span></div>")

    if a.site == "eh":
        jm_kpi = jm_block = ""
    elif a.site == "jm":
        eh_kpi = eh_block = ""
        delta_rows = []

    doc = f"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<title>采集报表 {now:%Y-%m-%d %H:%M}</title><style>{CSS}</style></head><body>
<header><h1>E-Hentai &amp; JMComic 热度报表</h1>
<div class="sub">生成时间 {now:%Y-%m-%d %H:%M:%S} &nbsp;·&nbsp; 数据库 {html.escape(os.path.basename(a.db))}
&nbsp;·&nbsp; 只采元数据，不下载图片</div></header>

<div class="kpis">
  {eh_kpi}
  {jm_kpi}
</div>

{eh_block}

{jm_block}

<h2>增量热度（两次快照对比，按每日新增收藏）</h2>
<table class="grid"><thead><tr><th>#</th><th>每日+</th><th>总增</th><th>现收藏</th><th>间隔</th>
<th>画廊</th></tr></thead><tbody>{''.join(delta_rows) or "<tr><td colspan=6>基线不足：至少需要两次间隔较久的快照（每日任务跑一天后才有）</td></tr>"}</tbody></table>

<footer>热度 = (0.55·log1p(收藏×3) + 0.20·贝叶斯评分/10·log1p(收藏+50) + 0.15·log1p(页数)
 + 0.10·log1p(种子×5)) × (1+天数/45)⁻¹<br>
数据来源：e-hentai.org api.php（元数据）+ 画廊详情页（收藏数）</footer>
{JS}

</body></html>"""

    with open(a.out, "w", encoding="utf-8") as f:
        f.write(doc)

    # 终端摘要
    print(f"画廊 {total} 条 | 有收藏数 {withfav} ({withfav*100//max(1,total)}%) | "
          f"标签 {tagcnt} 个 / 关联 {taglinks} | 快照 {snaps}")
    print(f"\n热度 TOP 5:")
    for i, (h, r) in enumerate(scored[:5], 1):
        print(f"  {i}. {h:5.2f}  ♥{r['favs'] or 0:<7} {r['filecount'] or 0:>5}p  "
              f"{(r['title'] or '')[:56]}")
    print(f"\n已生成 {a.out}  ({os.path.getsize(a.out)//1024} KB)")

    if a.open:
        try:
            os.startfile(a.out)  # Windows
        except AttributeError:
            subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", a.out])


if __name__ == "__main__":
    main()
