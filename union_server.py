# -*- coding: utf-8 -*-
"""
本子统计库 · 统一服务（端口 8780）

数据源：union.db（跨站合并后的作品层）
功能：FTS5 全文搜索、多条件筛选（标签 AND/OR、页数、评分、时间、站点）、
      榜单（周/月/年/总榜）、标签榜、作者榜、共现推荐、数据质量、JSON API、入库接口。

用法：python union_server.py --port 8780
"""
import argparse
import html as _html
import json
import os
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "union.db")

RATE_EXPR = "(CASE WHEN w.views > 0 AND w.likes <= w.views THEN CAST(w.likes AS REAL) / w.views ELSE 0 END)"
RATE_SEL = "CASE WHEN w.views > 0 AND w.likes <= w.views THEN ROUND(CAST(w.likes AS REAL) / w.views, 5) ELSE NULL END AS like_rate"
SORTS = {"heat": "w.heat_pct", "favs": "w.favs", "views": "w.views",
         "likes": "w.likes", "comments": "w.comments", "rating": "w.rating",
         "bayes": "w.bayes", "pages": "w.pages", "year": "w.year",
         "posted": "w.posted", "like_rate": RATE_EXPR,
         "like_pct": "w.like_pct", "likes_all": "w.likes_all"}


def conn():
    c = sqlite3.connect(DB, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def qall(sql, args=()):
    c = conn()
    try:
        return [dict(r) for r in c.execute(sql, args)]
    finally:
        c.close()


def q1(sql, args=()):
    c = conn()
    try:
        r = c.execute(sql, args).fetchone()
        return dict(r) if r else {}
    finally:
        c.close()


def parse_tags(p):
    """tags=ns:tag,ns:tag  或  tags=巨乳,純愛（没写 namespace 的按 tag 匹配）"""
    out = []
    for t in (p.get("tags", [""])[0] or "").split(","):
        t = t.strip()
        if not t:
            continue
        if ":" in t:
            ns, tg = t.split(":", 1)
            out.append((ns.strip(), tg.strip()))
        else:
            out.append((None, t))
    return out


def api_search(p):
    q = (p.get("q", [""])[0] or "").strip()
    tags = parse_tags(p)
    mode = (p.get("tag_mode", ["and"])[0] or "and").lower()
    site = (p.get("site", ["both"])[0] or "both").lower()
    page = max(1, int(p.get("page", ["1"])[0]))
    size = min(200, int(p.get("size", ["50"])[0]))
    sort = SORTS.get(p.get("sort", ["heat"])[0], "w.heat_pct")
    direction = "ASC" if p.get("dir", ["desc"])[0].lower() == "asc" else "DESC"

    where, args = [], []
    if q:
        where.append("w.work_id IN (SELECT rowid FROM work_fts WHERE work_fts MATCH ?)")
        args.append(q)
    if site in ("eh", "jm"):
        where.append("EXISTS (SELECT 1 FROM work_site ws WHERE ws.work_id=w.work_id AND ws.site=?)")
        args.append(site)
    if tags:
        conds = []
        for ns, tg in tags:
            if ns:
                conds.append("EXISTS (SELECT 1 FROM work_tag t WHERE t.work_id=w.work_id "
                             "AND t.ns=? AND (t.tag=? OR t.zh=?))")
                args += [ns, tg, tg]
            else:
                conds.append("EXISTS (SELECT 1 FROM work_tag t WHERE t.work_id=w.work_id "
                             "AND (t.tag=? OR t.zh=?))")
                args += [tg, tg]
        where.append("(" + (" AND ".join(conds) if mode == "and" else " OR ".join(conds)) + ")")
    if p.get("author"):
        where.append("EXISTS (SELECT 1 FROM work_author wa WHERE wa.work_id=w.work_id "
                     "AND wa.name=?)")
        args.append(p["author"][0])
    if p.get("pages_min"):
        where.append("w.pages >= ?"); args.append(int(p["pages_min"][0]))
    if p.get("pages_max"):
        where.append("w.pages <= ?"); args.append(int(p["pages_max"][0]))
    if p.get("rating_min"):
        where.append("w.rating >= ?"); args.append(float(p["rating_min"][0]))
    if p.get("year_min"):
        where.append("w.year >= ?"); args.append(int(p["year_min"][0]))
    if p.get("year_max"):
        where.append("w.year <= ?"); args.append(int(p["year_max"][0]))
    if p.get("min_views"):
        where.append("w.views >= ?"); args.append(int(p["min_views"][0]))
    elif p.get("sort", ["heat"])[0] == "like_rate":
        where.append("w.views >= ?"); args.append(1000)

    w = ("WHERE " + " AND ".join(where)) if where else ""
    rows = qall(f"""SELECT w.work_id, w.title, w.title_eh, w.title_jm, w.pages, w.year,
                           w.posted, w.eh_gid, w.jm_id, w.cover, w.n_sites, w.n_tags,
                           w.favs, w.views, w.likes, w.comments, w.rating, w.bayes,
                           w.heat, w.heat_pct, w.lang, w.likes_all, w.like_pct, {RATE_SEL}
                    FROM work w {w} ORDER BY {sort} {direction}, w.likes_all DESC LIMIT ? OFFSET ?""",
                tuple(args) + (size, (page - 1) * size))
    total = q1(f"SELECT COUNT(*) n FROM work w {w}", tuple(args)).get("n", 0)
    for r in rows:
        for k in ("title", "title_eh", "title_jm"):
            if r.get(k): r[k] = _html.unescape(r[k])
    # 给每条带上前几个标签
    for r in rows:
        ts = qall("SELECT ns, tag, zh FROM work_tag WHERE work_id=? LIMIT 8", (r["work_id"],))
        r["tags"] = [(t["zh"] or f"{t['ns']}:{t['tag']}") for t in ts]
    return {"rows": rows, "total": total, "page": page, "size": size}


def api_work(wid):
    r = q1("SELECT * FROM work WHERE work_id=?", (wid,))
    if not r:
        return {"error": "not found"}
    r["sites"] = qall("SELECT * FROM work_site WHERE work_id=?", (wid,))
    r["tags"] = qall("SELECT ns,tag,zh FROM work_tag WHERE work_id=?", (wid,))
    r["authors"] = qall("SELECT name,role FROM work_author WHERE work_id=?", (wid,))
    # 推荐：对前 12 个标签逐个查共现，合并去重取强关联
    rec, seen = [], {}
    for t in r["tags"][:12]:
        for x in qall("SELECT b_ns, b_tag, n FROM cooccur WHERE a_ns=? AND a_tag=? "
                      "ORDER BY n DESC LIMIT 6", (t["ns"], t["tag"])):
            k = (x["b_ns"], x["b_tag"])
            if k not in seen:
                seen[k] = x
                rec.append(x)
    rec.sort(key=lambda x: -x["n"])
    r["also"] = rec[:12]
    return r


def api_leaderboard(p):
    window = (p.get("window", ["all"])[0] or "all").lower()
    site = (p.get("site", ["both"])[0] or "both").lower()
    tag = (p.get("tag", [""])[0] or "").strip()
    top = min(200, int(p.get("top", ["50"])[0]))
    sort = SORTS.get(p.get("sort", ["heat"])[0], "w.heat_pct")
    where, args = [], []
    now = time.time()
    spans = {"week": 7 * 86400, "month": 30 * 86400, "year": 365 * 86400}
    if window in spans:
        where.append("w.posted >= ?"); args.append(int(now - spans[window]))
    if site in ("eh", "jm"):
        where.append("EXISTS (SELECT 1 FROM work_site ws WHERE ws.work_id=w.work_id AND ws.site=?)")
        args.append(site)
    if tag:
        if ":" in tag:
            ns, tg = tag.split(":", 1)
            where.append("EXISTS (SELECT 1 FROM work_tag t WHERE t.work_id=w.work_id "
                         "AND t.ns=? AND (t.tag=? OR t.zh=?))")
            args += [ns, tg, tg]
        else:
            where.append("EXISTS (SELECT 1 FROM work_tag t WHERE t.work_id=w.work_id "
                         "AND (t.tag=? OR t.zh=?))")
            args += [tag, tag]
    if p.get("min_views"):
        where.append("w.views >= ?"); args.append(int(p["min_views"][0]))
    elif p.get("sort", ["heat"])[0] == "like_rate":
        where.append("w.views >= ?"); args.append(1000)
    w = ("WHERE " + " AND ".join(where)) if where else ""
    rows = qall(f"""SELECT w.work_id,w.title,w.title_eh,w.title_jm,w.pages,w.year,w.eh_gid,w.jm_id,
                    w.cover,w.n_sites,w.favs,w.views,w.likes,w.rating,w.heat,w.heat_pct,w.likes_all,w.like_pct, {RATE_SEL}
                    FROM work w {w} ORDER BY {sort} DESC, w.likes_all DESC LIMIT ?""", tuple(args) + (top,))
    return {"rows": rows, "window": window, "site": site, "tag": tag}


def api_tags(p):
    """统一简体中文标签（tag_uni）：跨站归并后的名字"""
    q = (p.get("q", [""])[0] or "").strip()
    site = (p.get("site", ["both"])[0] or "both").lower()
    page = max(1, int(p.get("page", ["1"])[0]))
    size = min(200, int(p.get("size", ["50"])[0]))
    sort = {"heat": "heat DESC", "n": "n_works DESC", "name": "name ASC"}.get(
        p.get("sort", ["heat"])[0], "heat DESC")
    where, args = [], []
    if q:
        where.append("name LIKE ?"); args.append(f"%{q}%")
    if site == "jm":
        where.append("n_jm > 0")
    elif site == "eh":
        where.append("n_eh > 0")
    w = ("WHERE " + " AND ".join(where)) if where else ""
    rows = qall(f"SELECT name AS tag, n_works, n_eh, n_jm, heat FROM tag_uni {w} "
                f"ORDER BY {sort} LIMIT ? OFFSET ?",
                tuple(args) + (size, (page - 1) * size))
    tot = q1(f"SELECT COUNT(*) n FROM tag_uni {w}", tuple(args)).get("n", 0)
    return {"rows": rows, "total": tot, "page": page, "size": size}


def api_authors(p):
    q = (p.get("q", [""])[0] or "").strip()
    page = max(1, int(p.get("page", ["1"])[0]))
    size = min(200, int(p.get("size", ["50"])[0]))
    where, args = [], []
    if q:
        where.append("name LIKE ?"); args.append(f"%{q}%")
    w = ("WHERE " + " AND ".join(where)) if where else ""
    rows = qall(f"SELECT name,n_works,heat,likes FROM author {w} ORDER BY heat DESC LIMIT ? OFFSET ?",
                tuple(args) + (size, (page - 1) * size))
    tot = q1(f"SELECT COUNT(*) n FROM author {w}", tuple(args)).get("n", 0)
    return {"rows": rows, "total": tot, "page": page, "size": size}


def api_cooccur(p):
    t = (p.get("tag", [""])[0] or "").strip()
    if not t:
        return {"rows": []}
    if ":" in t:
        ns, tg = t.split(":", 1)
        rows = qall("SELECT b_ns as ns,b_tag as tag,n FROM cooccur WHERE a_ns=? AND a_tag=? "
                    "ORDER BY n DESC LIMIT 30", (ns, tg))
    else:
        rows = qall("SELECT b_ns as ns,b_tag as tag,n FROM cooccur WHERE a_tag=? "
                    "ORDER BY n DESC LIMIT 30", (t,))
    return {"rows": rows}


def api_quality():
    tot = q1("SELECT COUNT(*) n, SUM(n_sites>1) m, SUM(rating>0) r, SUM(views>0) v, "
             "SUM(favs>0) f, SUM(pages>0) p FROM work")
    return {
        "works": tot.get("n", 0), "merged": tot.get("m", 0),
        "with_rating": tot.get("r", 0), "with_views": tot.get("v", 0),
        "with_favs": tot.get("f", 0), "with_pages": tot.get("p", 0),
        "dup_candidates": q1("SELECT COUNT(*) n FROM dup_candidate").get("n", 0),
        "covered_tags": q1("SELECT COUNT(*) n FROM tag WHERE n_works>0").get("n", 0),
        "covered_authors": q1("SELECT COUNT(*) n FROM author WHERE n_works>0").get("n", 0),
        "top_dups": qall("SELECT * FROM dup_candidate ORDER BY sim DESC LIMIT 20"),
    }


def admin_ingest(payload):
    """POST /api/ingest 入库（最小实现：按标题找工作，找不到新建）"""
    items = payload.get("items") or []
    c = conn()
    n_new = n_upd = 0
    try:
        for it in items:
            title = (it.get("title") or "").strip()
            if not title:
                continue
            site = it.get("site") or "?"
            sid = str(it.get("site_id") or it.get("id") or "")
            row = c.execute("SELECT work_id FROM work WHERE title=? LIMIT 1", (title,)).fetchone()
            if row:
                wid_ = row[0]; n_upd += 1
            else:
                wid_ = (c.execute("SELECT IFNULL(MAX(work_id),0)+1 FROM work").fetchone()[0])
                c.execute("INSERT INTO work(work_id,title,pages,posted,heat,n_sites) VALUES(?,?,?,?,?,1)",
                          (wid_, title, it.get("pages") or 0, it.get("posted") or 0,
                           it.get("heat") or 0))
                n_new += 1
            c.execute("INSERT OR IGNORE INTO work_site VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,45)",
                      (wid_, site, sid, title, it.get("url") or "", it.get("cover") or "",
                       it.get("pages") or 0, it.get("posted") or 0, it.get("favs") or 0,
                       it.get("views") or 0, it.get("likes") or 0, it.get("comments") or 0,
                       it.get("rating") or 0, it.get("heat") or 0))
        c.execute("INSERT INTO ingest_log(ts,source,rows,note) VALUES(?,?,?,?)",
                  (time.strftime("%Y-%m-%d %H:%M:%S"), payload.get("source") or "api",
                   len(items), f"new {n_new} / upd {n_upd}"))
        c.commit()
    finally:
        c.close()
    return {"ok": True, "new": n_new, "updated": n_upd}


PAGE = r"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>本子统计库</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#0b0e13;color:#e6e6e6;font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
header{padding:14px 22px;border-bottom:1px solid #1e2532;display:flex;gap:16px;align-items:baseline;flex-wrap:wrap}
h1{font-size:17px;margin:0}.dim{color:#8b93a7;font-size:12px}a{color:#7ea6ff;text-decoration:none;font-size:13px}
.tabs{display:flex;gap:6px;padding:10px 22px 0;flex-wrap:wrap}
.tab{padding:6px 13px;border-radius:8px 8px 0 0;background:#141a24;border:1px solid #222b3a;border-bottom:none;color:#8b93a7;cursor:pointer;font-size:13px}
.tab.on{color:#7ee2b8;background:#182030}
.panel{display:none;padding:14px 22px 40px}.panel.on{display:block}
.bar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px}
input,select{background:#161b26;border:1px solid #2a3348;color:#e6e6e6;border-radius:8px;padding:6px 10px;font-size:13px}
input[type=number]{width:100px}button{background:#1c2333;border:1px solid #2a3348;color:#9fb3ff;border-radius:7px;padding:6px 12px;cursor:pointer;font-size:12px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(168px,1fr));gap:12px}
.cd{background:#141a24;border:1px solid #222b3a;border-radius:10px;overflow:hidden;cursor:pointer;transition:.15s;position:relative}
.cd:hover{border-color:#3a4d75;transform:translateY(-2px)}
.cd img{width:100%;aspect-ratio:3/4;object-fit:cover;background:#1c2333;display:block}
.cd .ph{width:100%;aspect-ratio:3/4;display:flex;align-items:center;justify-content:center;
color:#3c4a63;font-size:12px;background:#111826;text-align:center;padding:8px}
.cd .t{font-size:12px;padding:6px 8px;height:58px;overflow:hidden;line-height:1.35}
.cd .m{display:flex;justify-content:space-between;font-size:11px;color:#8b93a7;padding:0 8px 8px}
.cd .badge{position:absolute;top:6px;left:6px;background:rgba(0,0,0,.65);color:#7ee2b8;
font-size:10px;padding:1px 6px;border-radius:6px}
#modal{position:fixed;inset:0;background:rgba(0,0,0,.72);display:none;align-items:flex-start;
justify-content:center;z-index:99;padding:30px 16px;overflow:auto}
#modal.on{display:flex}
.modal-box{background:#101620;border:1px solid #263149;border-radius:12px;max-width:900px;width:100%;padding:18px}
.modal-box h2{font-size:15px;margin:0 0 10px}
.modal-box .row{display:flex;gap:16px;flex-wrap:wrap}
.modal-box .cov{width:190px;flex:0 0 190px}
.modal-box .cov img{width:100%;border-radius:8px;background:#1c2333}
.modal-box .info{flex:1;min-width:260px;font-size:13px}
.modal-box table{margin-top:10px}
.close{float:right;cursor:pointer;color:#8b93a7;font-size:18px;line-height:1}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{padding:6px 8px;border-bottom:1px solid #1a212e;text-align:left}
th{color:#8b93a7;font-weight:500;font-size:12px;position:sticky;top:0;background:#0e131b}
tr:hover td{background:#131924}.num{text-align:right;font-variant-numeric:tabular-nums}.hi{color:#7ee2b8}
.ttl{max-width:520px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
img.th{width:44px;height:44px;object-fit:cover;border-radius:5px;background:#1c2333}
.tag{display:inline-block;background:#1a2233;border:1px solid #263149;border-radius:4px;padding:0 5px;margin:1px 3px 1px 0;font-size:11px;color:#9fb3ff;cursor:pointer}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:6px 0 14px}
.card{background:#141a24;border:1px solid #222b3a;border-radius:10px;padding:10px 13px}
.card b{display:block;font-size:19px;color:#7ee2b8}.card span{color:#8b93a7;font-size:12px}
</style></head><body>
<header><h1>本子统计库 · 跨站合并</h1><a href="http://127.0.0.1:8770/monitor">监控</a><span class="dim" id="upd"></span></header>
<div class="tabs">
<div class="tab on" data-t="s">搜索</div><div class="tab" data-t="b">榜单</div>
<div class="tab" data-t="t">标签</div><div class="tab" data-t="a">作者</div>
<div class="tab" data-t="q">数据质量</div></div>

<div class="panel on" id="p-s">
<div class="bar"><input id="q" placeholder="搜索标题 / 作者 / 标签（FTS5）…" style="flex:1;min-width:240px">
<input id="tg" placeholder="tags: female:big breasts, language:chinese（AND/OR）" style="min-width:240px">
<select id="tm"><option value="and">标签 AND</option><option value="or">标签 OR</option></select>
<select id="st"><option value="both">两站</option><option value="eh">仅 E-H</option><option value="jm">仅 JM</option></select>
<select id="so"><option value="heat">按热度分位</option><option value="favs">按收藏</option><option value="views">按浏览</option>
<option value="likes">按点赞</option><option value="like_rate">按点赞率（赞/浏览）</option><option value="like_pct">按赞藏综合分位</option><option value="likes_all">按赞藏总数</option><option value="bayes">按贝叶斯评分</option><option value="pages">按页数</option><option value="year">按年份</option></select>
<select id="dr"><option value="desc">↓ 降序</option><option value="asc">↑ 升序</option></select>
<button onclick="search(1)">搜索</button><button id="vw" onclick="toggleView()">卡片视图</button></div>
<div class="bar">页数 <input id="pmin" type="number" placeholder="min"> – <input id="pmax" type="number" placeholder="max">
评分≥ <input id="rmin" type="number" step="0.1" placeholder="如 4.5">
年份 <input id="ymin" type="number" placeholder="2015"> – <input id="ymax" type="number" placeholder="2026">
浏览≥ <input id="vmin" type="number" placeholder="1000">
<button onclick="preset('hot')" title="只看两站都有的作品：E-H 评分≥4.5 且 JM 浏览≥1万">🔥 高分热作</button>
<span class="dim" id="info"></span> <span id="achip"></span></div>
<table id="rest"></table><div id="pg" class="bar"></div></div>

<div class="panel" id="p-b">
<div class="bar"><select id="bw"><option value="all">总榜</option><option value="year">年榜</option><option value="month">月榜</option><option value="week">周榜</option></select>
<select id="bs"><option value="both">两站</option><option value="eh">仅 E-H</option><option value="jm">仅 JM</option></select>
<select id="bso"><option value="heat">按热度分位</option><option value="like_pct">按赞藏综合分位</option><option value="like_rate">按点赞率</option><option value="likes">按点赞</option><option value="views">按浏览</option></select>
<input id="bt" placeholder="按标签切分，如 female:big breasts 或 純愛" style="min-width:220px">
<button onclick="board()">查看</button></div><table id="restb"></table></div>

<div class="panel" id="p-t">
<div class="bar"><input id="qt" placeholder="搜索标签…"><select id="ts"><option value="both">全部</option><option value="eh">E-H</option><option value="jm">JM</option></select>
<select id="tso"><option value="heat">按热度</option><option value="n">按作品数</option></select>
<button onclick="tags()">查询</button></div><table id="restt"></table><div id="pgt" class="bar"></div></div>

<div class="panel" id="p-a">
<div class="bar"><input id="qa" placeholder="搜索作者 / 社团…"><button onclick="authors()">查询</button></div>
<table id="resta"></table><div id="pga" class="bar"></div></div>

<div class="panel" id="p-q"><div id="qbody"></div></div>

<div id="modal" onclick="if(event.target.id==='modal')closeDetail()"></div>
<script>
const fmt = n => (n==null?'-':Number(n).toLocaleString());
const $ = s => document.querySelector(s);
let SP = 1, TP = 1, AP = 1, CUR_AUTHOR = '';
const thumb = r => r.cover ? `<img class="th" loading="lazy" src="${r.cover}" onerror="this.style.visibility='hidden'">` : '';
let VIEW = localStorage.getItem('uv') || 'grid';
function toggleView(){ VIEW = VIEW==='table' ? 'grid' : 'table'; localStorage.setItem('uv', VIEW);
  document.getElementById('vw').textContent = VIEW==='table' ? '卡片视图' : '表格视图'; search(SP); }
function ph(r){ return `<div class="ph">${r.eh_gid ? 'E-H ' + r.eh_gid : 'JM ' + r.jm_id}</div>`; }
function badge(r){ return r.n_sites>1 ? '<span class="badge">两站</span>' :
  (r.eh_gid ? '<span class="badge" style="color:#9fb3ff">E-H</span>' : '<span class="badge" style="color:#ffb86b">JM</span>'); }
function card(r){
  const im = r.cover ? `<img loading="lazy" src="${r.cover}" onerror="this.style.opacity=0.08">` : ph(r);
  const m = r.eh_gid ? `收藏 ${fmt(r.favs)}` : `浏览 ${fmt(r.views)}`;
  const rt = (r.like_rate!=null) ? ` · 赞率 ${(r.like_rate*100).toFixed(1)}%` : '';
  return `<div class="cd" onclick="detail(${r.work_id})">${badge(r)}${im}
    <div class="t" title="${txt(r.title)}">${txt(r.title)}</div>
    <div class="m"><span>${m}${rt}</span><span>${r.pages||'-'}页</span></div></div>`;
}
async function detail(id){
  const d = await (await fetch('/api/work/'+id)).json();
  if(d.error){ alert(d.error); return; }
  let h = `<div class="modal-box"><span class="close" onclick="closeDetail()">✕</span>
    <h2>${txt(d.title)}</h2><div class="row">
    <div class="cov">${d.cover?`<img src="${d.cover}">`:''}</div>
    <div class="info">
      <div>页数 <b>${d.pages||'-'}</b>　年份 <b>${d.year||'-'}</b>　站数 <b>${d.n_sites}</b>　热度分位 <b class="hi">${d.heat_pct?d.heat_pct.toFixed(1):'-'}</b></div>
      <div style="margin:6px 0">${d.tags.map(t=>`<span class="tag" onclick="closeDetail();addTag('${(t.zh||t.tag).replace(/'/g,'')}')">${txt(t.zh||t.tag)}</span>`).join('')}</div>
      <div class="dim">作者：${d.authors.map(a=>`<a href="javascript:void(0)" onclick="closeDetail();authorWorks(decodeURIComponent('${encodeURIComponent(a.name)}'))">${txt(a.name)}</a>`).join('、')||'-'}</div>
      ${d.also&&d.also.length?`<div style="margin-top:8px" class="dim">共现标签：${d.also.map(x=>`<span class="tag" onclick="closeDetail();addTag('${x.b_ns}:${x.b_tag}')">${txt(x.b_tag)} ×${x.n}</span>`).join('')}</div>`:''}
    </div></div>`;
  h += `<table><tr><th>站点</th><th>ID</th><th>标题</th><th>收藏</th><th>浏览</th><th>点赞</th><th>赞率</th><th>评论</th><th>评分</th><th>链接</th></tr>`;
  for(const s of d.sites){
    h += `<tr><td>${s.site.toUpperCase()}</td><td>${s.site_id}</td><td class="ttl">${txt(s.title)}</td>
      <td class="num">${fmt(s.favs)}</td><td class="num">${fmt(s.views)}</td><td class="num">${fmt(s.likes)}</td>
      <td class="num">${s.views>0 ? (s.likes/s.views*100).toFixed(2)+'%' : '-'}</td>
      <td class="num">${fmt(s.comments)}</td><td class="num">${s.rating?s.rating.toFixed(2):'-'}</td>
      <td><a href="${s.url}" target="_blank">打开</a></td></tr>`;
  }
  h += `</table></div>`;
  document.getElementById('modal').innerHTML = h;
  document.getElementById('modal').classList.add('on');
}
function closeDetail(){ document.getElementById('modal').classList.remove('on'); }


function txt(t){ return (t||'').replace(/&/g,'&amp;').replace(/</g,'&lt;'); }
function rateTxt(r){ return (r.like_rate!=null) ? (r.like_rate*100).toFixed(2)+'%' : '-'; }

function tagChips(tags){ return (tags||[]).map(t => `<span class="tag" onclick="addTag('${t.replace(/'/g,"")}')">${txt(t)}</span>`).join(''); }
function addTag(t){ const el=$('#tg'); el.value = el.value ? el.value.split(',').filter(x=>x.trim()).concat([t]).join(',') : t; search(1); }

function render(el, head, rows){ el.innerHTML = '<tr>'+head.map(h=>`<th>${h}</th>`).join('')+'</tr>' +
  rows.map(r=>'<tr>'+r.map(c=>`<td>${c}</td>`).join('')+'</tr>').join(''); }

function preset(k){ if(k==='hot'){ $('#rmin').value=4.5; $('#vmin').value=10000; $('#so').value='heat'; $('#st').value='both'; } search(1); }
async function search(page){
  SP = page||1;
  const p = new URLSearchParams({q:$('#q').value.trim(), tags:$('#tg').value.trim(), tag_mode:$('#tm').value,
    site:$('#st').value, sort:$('#so').value, dir:$('#dr').value, page:SP, size:50,
    pages_min:$('#pmin').value, pages_max:$('#pmax').value, rating_min:$('#rmin').value,
    year_min:$('#ymin').value, year_max:$('#ymax').value, min_views:$('#vmin').value});
  if(CUR_AUTHOR) p.set('author', CUR_AUTHOR);
  const d = await (await fetch('/api/search?'+p)).json();
  $('#info').textContent = `共 ${fmt(d.total)} 条`;
  if(VIEW === 'grid'){
    const prev = document.getElementById('rest');
    const div = document.createElement('div'); div.id='rest'; div.className='grid';
    div.innerHTML = d.rows.map(card).join('');
    prev.replaceWith(div);
  } else {
    const prev = document.getElementById('rest');
    if(prev.classList.contains('grid')){
      const tbl = document.createElement('table'); tbl.id='rest'; prev.replaceWith(tbl);
    }
    render(document.getElementById('rest'), ['#','','标题','站','页','年','收藏','浏览','赞','赞藏合计','点赞率','赞藏分位','评分','热度分位','标签'], d.rows.map((r,i)=>[
      (d.page-1)*d.size+i+1, thumb(r),
      `<a class="ttl" href="javascript:void(0)" onclick="detail(${r.work_id})">${txt(r.title)}</a>`,
      r.n_sites>1?'<span class="hi">两站</span>':(r.eh_gid?'E-H':'JM'),
      r.pages, r.year||'', fmt(r.favs), fmt(r.views), fmt(r.likes), fmt(r.likes_all),
      rateTxt(r), r.like_pct?r.like_pct.toFixed(1):'',
      r.rating?r.rating.toFixed(2):'', r.heat_pct?r.heat_pct.toFixed(1):'', tagChips(r.tags)]));
  }
  const pages = Math.max(1, Math.ceil(d.total/d.size));
  $('#pg').innerHTML = `<button onclick="search(${SP-1})" ${SP<=1?'disabled':''}>上一页</button>
    <span class="dim">第 ${SP}/${pages} 页</span>
    <button onclick="search(${SP+1})" ${SP>=pages?'disabled':''}>下一页</button>`;
}

async function board(){
  const p = new URLSearchParams({window:$('#bw').value, site:$('#bs').value, tag:$('#bt').value.trim(), top:50, sort:$('#bso').value});
  const d = await (await fetch('/api/leaderboard?'+p)).json();
  render($('#restb'), ['#','','标题','站','收藏','浏览','赞','点赞率','赞藏分位','热度分位'], d.rows.map((r,i)=>[
    i+1, thumb(r), `<a class="ttl" target="_blank" href="/api/work/${r.work_id}">${txt(r.title)}</a>`,
    r.n_sites>1?'两站':(r.eh_gid?'E-H':'JM'), fmt(r.favs), fmt(r.views), fmt(r.likes), rateTxt(r),
    r.like_pct?r.like_pct.toFixed(1):'', r.heat_pct?r.heat_pct.toFixed(1):'']));
}

async function tags(page){
  TP = page||1;
  const p = new URLSearchParams({q:$('#qt').value.trim(), site:$('#ts').value, sort:$('#tso').value, page:TP, size:60});
  const d = await (await fetch('/api/tags?'+p)).json();
  render($('#restt'), ['#','标签（简体中文）','作品数','E-H','JM','热度'], d.rows.map((r,i)=>[
    (d.page-1)*d.size+i+1, `<span class="tag" onclick="addTag('${String(r.tag).replace(/'/g,"")}')">${txt(r.tag)}</span>`,
    fmt(r.n_works), fmt(r.n_eh), fmt(r.n_jm), r.heat?r.heat.toFixed(0):'']));
  const pages = Math.max(1, Math.ceil(d.total/d.size));
  $('#pgt').innerHTML = `<button onclick="tags(${TP-1})" ${TP<=1?'disabled':''}>上一页</button>
    <span class="dim">共 ${fmt(d.total)} · 第 ${TP}/${pages} 页</span>
    <button onclick="tags(${TP+1})" ${TP>=pages?'disabled':''}>下一页</button>`;
}

function showTab(t){
  document.querySelectorAll('.tab').forEach(x=>x.classList.toggle('on', x.dataset.t===t));
  document.querySelectorAll('.panel').forEach(x=>x.classList.toggle('on', x.id==='p-'+t));
}
function authorWorks(name){
  CUR_AUTHOR = name;
  showTab('s');
  document.getElementById('achip').innerHTML =
    `<span class="tag" title="点击清除" onclick="clearAuthor()">作者：${txt(name)} ✕</span>`;
  search(1);
}
function clearAuthor(){ CUR_AUTHOR=''; document.getElementById('achip').innerHTML=''; search(1); }

async function authors(page){
  AP = page||1;
  const p = new URLSearchParams({q:$('#qa').value.trim(), page:AP, size:60});
  const d = await (await fetch('/api/authors?'+p)).json();
  render($('#resta'), ['#','作者','作品数','热度','点赞',''], d.rows.map((r,i)=>[
    (d.page-1)*d.size+i+1,
    `<a href="javascript:void(0)" onclick="authorWorks(decodeURIComponent('${encodeURIComponent(r.name)}'))">${txt(r.name)}</a>`,
    fmt(r.n_works), r.heat?r.heat.toFixed(0):'', fmt(r.likes),
    `<button onclick="authorWorks(decodeURIComponent('${encodeURIComponent(r.name)}'))">看作品</button>`]));
  const pages = Math.max(1, Math.ceil(d.total/d.size));
  $('#pga').innerHTML = `<button onclick="authors(${AP-1})" ${AP<=1?'disabled':''}>上一页</button>
    <span class="dim">共 ${fmt(d.total)} · 第 ${AP}/${pages} 页</span>
    <button onclick="authors(${AP+1})" ${AP>=pages?'disabled':''}>下一页</button>`;
}

async function quality(){
  const d = await (await fetch('/api/quality')).json();
  $('#qbody').innerHTML = `<div class="kpis">
    <div class="card"><b>${fmt(d.works)}</b><span>作品总数</span></div>
    <div class="card"><b>${fmt(d.merged)}</b><span>跨站合并</span></div>
    <div class="card"><b>${fmt(d.with_rating)}</b><span>有评分</span></div>
    <div class="card"><b>${fmt(d.with_views)}</b><span>有浏览</span></div>
    <div class="card"><b>${fmt(d.with_favs)}</b><span>有收藏</span></div>
    <div class="card"><b>${fmt(d.covered_tags)}</b><span>覆盖标签</span></div>
    <div class="card"><b>${fmt(d.dup_candidates)}</b><span>疑似重复</span></div></div>
    <h3 style="font-size:13px;color:#9fb3ff">疑似重复（人工确认队列）</h3>
    <table id="dups"></table>`;
  render($('#dups'), ['相似度','E-H gid','JM id'], d.top_dups.map(r=>[r.sim, r.eh_gid, r.jm_id]));
}

const init = {s:()=>search(1), b:board, t:()=>tags(1), a:()=>authors(1), q:quality};
document.querySelectorAll('.tab').forEach(t=>t.onclick=()=>{
  document.querySelectorAll('.tab').forEach(x=>x.classList.remove('on'));
  document.querySelectorAll('.panel').forEach(x=>x.classList.remove('on'));
  t.classList.add('on'); $('#p-'+t.dataset.t).classList.add('on'); init[t.dataset.t]();
});
$('#q').addEventListener('keydown', e=>{ if(e.key==='Enter') search(1); });
$('#tg').addEventListener('keydown', e=>{ if(e.key==='Enter') search(1); });
document.getElementById('vw').textContent = VIEW==='table' ? '卡片视图' : '表格视图';
search(1);
</script></body></html>"""


class H(BaseHTTPRequestHandler):
    def _send(self, body, ctype="application/json; charset=utf-8", code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        p = parse_qs(u.query)
        path = u.path
        try:
            if path in ("/", "/index.html"):
                return self._send(PAGE.encode(), "text/html; charset=utf-8")
            if path == "/api/search":
                return self._send(json.dumps(api_search(p), ensure_ascii=False).encode())
            if path.startswith("/api/work/"):
                return self._send(json.dumps(api_work(int(path.rsplit("/", 1)[1])),
                                              ensure_ascii=False).encode())
            if path == "/api/leaderboard":
                return self._send(json.dumps(api_leaderboard(p), ensure_ascii=False).encode())
            if path == "/api/tags":
                return self._send(json.dumps(api_tags(p), ensure_ascii=False).encode())
            if path == "/api/authors":
                return self._send(json.dumps(api_authors(p), ensure_ascii=False).encode())
            if path == "/api/cooccur":
                return self._send(json.dumps(api_cooccur(p), ensure_ascii=False).encode())
            if path == "/api/quality":
                return self._send(json.dumps(api_quality(), ensure_ascii=False).encode())
            self._send(b'{"error":"not found"}', code=404)
        except Exception as e:
            self._send(json.dumps({"error": str(e)[:200]}).encode(), code=500)

    def do_POST(self):
        if self.path == "/api/ingest":
            n = int(self.headers.get("Content-Length") or 0)
            try:
                payload = json.loads(self.rfile.read(n).decode("utf-8"))
                res = admin_ingest(payload)
            except Exception as e:
                res = {"ok": False, "error": str(e)[:200]}
            return self._send(json.dumps(res, ensure_ascii=False).encode())
        self._send(b'{"error":"not found"}', code=404)

    def log_message(self, *a):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8780)
    a = ap.parse_args()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), H)
    print(f"[union_server] http://127.0.0.1:{a.port}/", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
