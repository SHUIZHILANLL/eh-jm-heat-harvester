# -*- coding: utf-8 -*-
"""
统计仪表盘服务（替代 report_server，端口 8770）

页面：/            单页仪表盘（总览 / E-H 画廊 / JM 专辑 / 标签 / 分类 / 趋势）
接口：/api/overview /api/gallery /api/album /api/eh_tag /api/jm_tag /api/cats /api/trend
      /monitor    采集监控页
      /monitor.json

数据源：eh.db（明细）+ jm.db（明细）+ stats.db（预聚合）
明细排序走 gallery.heat / album.heat 索引，标签排序走 stats 表索引 —— 都是毫秒级。

用法：python dashboard.py --port 8770
"""
import argparse
import json
import os
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
EH = os.path.join(HERE, "eh.db")
JM = os.path.join(HERE, "jm.db")
ST = os.path.join(HERE, "stats.db")
MON = os.path.join(HERE, "monitor.json")


def conn(path):
    c = sqlite3.connect(path, timeout=20)
    c.row_factory = sqlite3.Row
    return c


def q1(sql, args=(), path=ST):
    try:
        c = conn(path)
        row = c.execute(sql, args).fetchone()
        c.close()
        return dict(row) if row else {}
    except Exception:
        return {}


def qall(sql, args=(), path=ST):
    try:
        c = conn(path)
        rows = [dict(r) for r in c.execute(sql, args)]
        c.close()
        return rows
    except Exception:
        return []


# ---------------------------------------------------------------- API
def api_overview():
    eh = q1("SELECT COUNT(*) n, SUM(favs>0) f, SUM(heat) h FROM gallery", path=EH)
    jm = q1("SELECT COUNT(*) n, SUM(views>0) d, SUM(heat) h FROM album", path=JM)
    st = q1("SELECT (SELECT COUNT(*) FROM eh_tag) et, (SELECT COUNT(*) FROM jm_tag) jt,"
            " (SELECT v FROM meta WHERE k='built_at') built")
    top_eh = qall("SELECT gid,title,favs,rating,filecount,heat,category,thumb "
                  "FROM gallery ORDER BY heat DESC LIMIT 8", path=EH)
    top_jm = qall("SELECT album_id,name,views,likes,comments,heat "
                  "FROM album ORDER BY heat DESC LIMIT 8", path=JM)
    return {
        "eh": {"total": eh.get("n") or 0, "favs": eh.get("f") or 0},
        "jm": {"total": jm.get("n") or 0, "details": jm.get("d") or 0},
        "stats": st,
        "top_eh": top_eh, "top_jm": top_jm,
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


COLS_G = {"heat": "heat", "favs": "favs", "rating": "rating",
          "pages": "filecount", "new": "posted", "title": "title", "category": "category"}
COLS_A = {"heat": "heat", "views": "views", "likes": "likes",
          "comments": "comments", "new": "album_id", "name": "name"}
COLS_T = {"heat": "heat", "n": "n", "favs": "favs", "rating": "avg_rating",
          "pages": "avg_pages", "tag": "tag"}
COLS_JT = {"heat": "heat", "n": "n", "likes": "likes", "views": "views",
           "comments": "comments", "tag": "tag"}


def order_sql(cols, p, default="heat"):
    """sort=heat&dir=asc → 'heat ASC'；非法值回落到默认列"""
    key = p.get("sort", [default])[0]
    col = cols.get(key, cols[default])
    direction = "ASC" if p.get("dir", ["desc"])[0].lower() == "asc" else "DESC"
    return f"{col} {direction}"


def api_gallery(p):
    sort = order_sql(COLS_G, p)
    page = max(1, int(p.get("page", ["1"])[0]))
    size = min(200, int(p.get("size", ["50"])[0]))
    where, args = [], []
    if p.get("q"):
        where.append("(title LIKE ? OR title_jpn LIKE ? OR tags LIKE ?)")
        kw = f"%{p['q'][0]}%"
        args += [kw, kw, kw]
    if p.get("cat"):
        where.append("category = ?")
        args.append(p["cat"][0])
    w = ("WHERE " + " AND ".join(where)) if where else ""
    rows = qall(f"SELECT gid,token,title,category,favs,rating,filecount,heat,"
                f"uploader,posted,thumb FROM gallery {w} ORDER BY {sort} LIMIT ? OFFSET ?",
                tuple(args) + (size, (page - 1) * size), path=EH)
    tot = q1(f"SELECT COUNT(*) n FROM gallery {w}", tuple(args), path=EH)
    return {"rows": rows, "total": tot.get("n") or 0, "page": page, "size": size}


def api_album(p):
    sort = order_sql(COLS_A, p)
    page = max(1, int(p.get("page", ["1"])[0]))
    size = min(200, int(p.get("size", ["50"])[0]))
    where, args = [], []
    if p.get("q"):
        where.append("(name LIKE ? OR authors LIKE ? OR tags LIKE ?)")
        kw = f"%{p['q'][0]}%"
        args += [kw, kw, kw]
    w = ("WHERE " + " AND ".join(where)) if where else ""
    rows = qall(f"SELECT album_id,name,authors,category,page_count,views,likes,"
                f"comments,heat FROM album {w} ORDER BY {sort} LIMIT ? OFFSET ?",
                tuple(args) + (size, (page - 1) * size), path=JM)
    tot = q1(f"SELECT COUNT(*) n FROM album {w}", tuple(args), path=JM)
    return {"rows": rows, "total": tot.get("n") or 0, "page": page, "size": size}


def api_eh_tag(p):
    sort = order_sql(COLS_T, p)
    page = max(1, int(p.get("page", ["1"])[0]))
    size = min(200, int(p.get("size", ["50"])[0]))
    where, args = [], []
    if p.get("ns"):
        where.append("ns = ?")
        args.append(p["ns"][0])
    if p.get("q"):
        where.append("(tag LIKE ? OR zh LIKE ?)")
        args += [f"%{p['q'][0]}%"] * 2
    w = ("WHERE " + " AND ".join(where)) if where else ""
    rows = qall(f"SELECT ns,tag,zh,n,favs,avg_rating,avg_pages,heat FROM eh_tag {w} "
                f"ORDER BY {sort} LIMIT ? OFFSET ?", tuple(args) + (size, (page - 1) * size))
    tot = q1(f"SELECT COUNT(*) n FROM eh_tag {w}", tuple(args))
    ns = qall("SELECT ns, COUNT(*) n, SUM(n) g FROM eh_tag GROUP BY ns ORDER BY SUM(n) DESC")
    return {"rows": rows, "total": tot.get("n") or 0, "page": page, "size": size, "ns": ns}


def api_jm_tag(p):
    sort = order_sql(COLS_JT, p)
    page = max(1, int(p.get("page", ["1"])[0]))
    size = min(200, int(p.get("size", ["50"])[0]))
    where, args = [], []
    if p.get("q"):
        where.append("tag LIKE ?")
        args.append(f"%{p['q'][0]}%")
    w = ("WHERE " + " AND ".join(where)) if where else ""
    rows = qall(f"SELECT tag,n,views,likes,comments,heat FROM jm_tag {w} "
                f"ORDER BY {sort} LIMIT ? OFFSET ?", tuple(args) + (size, (page - 1) * size))
    tot = q1(f"SELECT COUNT(*) n FROM jm_tag {w}", tuple(args))
    return {"rows": rows, "total": tot.get("n") or 0, "page": page, "size": size}


def api_cats():
    return {
        "eh": qall("SELECT * FROM eh_cat ORDER BY heat DESC"),
        "jm": qall("SELECT * FROM jm_cat ORDER BY heat DESC"),
        "uploader": qall("SELECT * FROM eh_uploader ORDER BY heat DESC LIMIT 100"),
        "author": qall("SELECT * FROM jm_author ORDER BY likes DESC LIMIT 100"),
    }


def api_trend():
    rows = qall("SELECT substr(date(posted,'unixepoch'),1,10) d, COUNT(*) n "
                "FROM gallery WHERE posted>0 GROUP BY d ORDER BY d DESC LIMIT 60",
                path=EH)
    rows.reverse()
    return {"eh_daily": rows}


MONITOR_PAGE = r"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="5">
<title>采集监控</title><style>
*{box-sizing:border-box}
body{margin:0;background:#0b0e13;color:#e6e6e6;font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
header{padding:16px 22px 8px;border-bottom:1px solid #1e2532;display:flex;gap:16px;align-items:baseline;flex-wrap:wrap}
h1{font-size:17px;margin:0;font-weight:600}
a{color:#7ea6ff;text-decoration:none;font-size:13px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;padding:16px 22px}
.card{background:#141a24;border:1px solid #222b3a;border-radius:10px;padding:11px 14px}
.card b{display:block;font-size:21px;color:#7ee2b8}
.card.warn b{color:#ffb86b}
.card span{color:#8b93a7;font-size:12px}
h2{font-size:14px;color:#9fb3ff;margin:22px 22px 8px}
table{width:calc(100% - 44px);margin:0 22px;border-collapse:collapse;font-size:13px}
th,td{padding:6px 9px;border-bottom:1px solid #1a212e;text-align:left}
th{color:#8b93a7;font-weight:500;font-size:12px}
.ok{color:#7ee2b8}.bad{color:#ff7a7a}.warnc{color:#ffb86b}.dim{color:#7b849b}
.pill{display:inline-block;padding:1px 8px;border-radius:10px;font-size:11px;
background:#17202e;border:1px solid #263149}
footer{color:#5f6b82;font-size:12px;padding:22px}
</style></head><body>
<header><h1>采集监控</h1><a href="/">← 返回统计库</a>
<span class="dim" id="upd">加载中…</span></header>
<div class="kpis" id="kpi"></div>
<h2>采集通道</h2><table id="lanes"></table>
<h2>出口端口</h2><table id="ports"></table>
<h2>JM 全量扫描（jm_full，独立进程）</h2><div id="jmfull" class="dim">无数据</div>
<h2>事件流</h2><table id="events"></table>
<footer>每 5 秒自动刷新 · 数据源 monitor.json · 监控进程 monitor.py（30 秒一轮，自动重启通道/代理）</footer>
<script>
const fmt = n => (n==null?'-':Number(n).toLocaleString());
fetch('/monitor.json?_=' + Date.now()).then(r=>r.json()).then(d=>{
  const s = d.stats||{}, rt = d.rate_per_s||{};
  document.getElementById('upd').textContent = '更新 ' + (d.updated||'') + ' · 第 ' + (d.round||0) + ' 轮';
  const kpis = [
    ['E-H 画廊', fmt(s.eh_total), ''],
    ['E-H 收藏数', fmt(s.eh_favs), ''],
    ['待补 favcount', fmt(s.eh_pending), (s.eh_pending||0)>3000?'warn':''],
    ['E-H 游标', fmt(s.eh_cursor), ''],
    ['JM 专辑', fmt(s.jm_total), ''],
    ['JM 有详情', fmt(s.jm_detail), ''],
    ['列表速率', (rt.eh_total||0).toFixed(1)+'/s', ''],
    ['收藏速率', (rt.eh_favs||0).toFixed(1)+'/s', ''],
    ['JM 详情速率', (rt.jm_detail||0).toFixed(1)+'/s', ''],
  ];
  document.getElementById('kpi').innerHTML = kpis.map(([k,v,c])=>
    `<div class="card ${c}"><b>${v}</b><span>${k}</span></div>`).join('');

  const lanes = d.lanes||{};
  document.getElementById('lanes').innerHTML =
    '<tr><th>通道</th><th>说明</th><th>状态</th><th>重启</th><th>游标静止</th></tr>' +
    Object.entries(lanes).map(([k,v])=>{
      let st = v.paused ? `<span class="warnc">暂停 ${Math.round((v.pause_left_s||0)/60)} 分钟</span>`
             : v.alive ? '<span class="ok">运行</span>' : '<span class="bad">停止</span>';
      if (v.external) st += ' <span class="pill">外部实例</span>';
      const stall = v.stall_s ? (v.stall_s>60 ? (v.stall_s/60).toFixed(0)+' 分钟' : v.stall_s+' 秒') : '—';
      return `<tr><td>${k}</td><td class="dim">${v.desc||''}</td><td>${st}</td>
              <td>${v.restarts||0}</td><td class="dim">${stall}</td></tr>`;
    }).join('');

  const ports = d.ports||{};
  const rows = Object.entries(ports);
  document.getElementById('ports').innerHTML = rows.length
    ? '<tr><th>端口</th><th>状态</th></tr>' + rows.map(([p,v])=>
        `<tr><td>${p}</td><td class="${v==='ok'?'ok':'bad'}">${v}</td></tr>`).join('')
    : '<tr><td colspan=2 class="dim">尚未探测（监控每 10 分钟探一次）</td></tr>';

  const jf = d.jm_full;
  if (jf) {
    document.getElementById('jmfull').innerHTML = `<div class="kpis">
      <div class="card"><b>${fmt(jf.albums)}</b><span>库内专辑</span></div>
      <div class="card"><b>+${fmt(jf.new)}</b><span>本轮新增</span></div>
      <div class="card"><b>${jf.rate_new_ps}/s</b><span>新增速率</span></div>
      <div class="card"><b>${jf.rate_req_ps}/s</b><span>请求速率</span></div>
      <div class="card"><b>${fmt(jf.done)} / ${fmt(jf.total)}</b><span>标签任务</span></div>
      <div class="card"><b>${jf.err}</b><span>错误</span></div>
    </div><div class="dim">阶段 ${jf.phase} · 已运行 ${jf.elapsed_s}s · ${jf.threads} 线程 · 请求 ${fmt(jf.req)} · 页 ${fmt(jf.pages)} · 更新 ${new Date(jf.ts*1000).toLocaleTimeString()}</div>`;
  } else {
    document.getElementById('jmfull').textContent = '无数据（jm_full 未在跑或未写状态）';
  }

  document.getElementById('events').innerHTML =
    '<tr><th>时间</th><th>级别</th><th>事件</th></tr>' +
    (d.events||[]).slice().reverse().map(e=>
      `<tr><td class="dim">${(e.t||'').slice(11)}</td>
       <td class="${e.level==='warn'?'warnc':'ok'}">${e.level}</td>
       <td>${e.msg}</td></tr>`).join('');
}).catch(e=>{
  document.getElementById('upd').textContent = '读取 monitor.json 失败：' + e;
});
</script></body></html>"""

# ---------------------------------------------------------------- 前端
PAGE = r"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>本子热度统计库</title><style>
*{box-sizing:border-box}
body{margin:0;background:#0b0e13;color:#e6e6e6;font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
header{padding:16px 22px 10px;border-bottom:1px solid #1e2532;display:flex;gap:18px;align-items:baseline;flex-wrap:wrap}
h1{font-size:17px;margin:0;font-weight:600}
.tabs{display:flex;gap:6px;flex-wrap:wrap;padding:10px 22px 0}
.tab{padding:6px 14px;border-radius:8px 8px 0 0;background:#141a24;border:1px solid #222b3a;border-bottom:none;
color:#8b93a7;cursor:pointer;font-size:13px}
.tab.on{color:#7ee2b8;background:#182030;border-color:#2b3a55}
.panel{display:none;padding:14px 22px 40px}
.panel.on{display:block}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:16px}
.card{background:#141a24;border:1px solid #222b3a;border-radius:10px;padding:10px 13px}
.card b{display:block;font-size:20px;color:#7ee2b8}
.card span{color:#8b93a7;font-size:12px}
.bar{display:flex;gap:8px;align-items:center;margin:8px 0 12px;flex-wrap:wrap}
input,select{background:#161b26;border:1px solid #2a3348;color:#e6e6e6;border-radius:8px;
padding:7px 11px;font-size:13px}
input{flex:1;min-width:200px}
button{background:#1c2333;border:1px solid #2a3348;color:#9fb3ff;border-radius:7px;
padding:6px 12px;cursor:pointer;font-size:12px}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:6px 8px;border-bottom:1px solid #1a212e;text-align:left}
th{color:#8b93a7;font-weight:500;font-size:12px;position:sticky;top:0;background:#0e131b}
tr:hover td{background:#131924}
.num{text-align:right;font-variant-numeric:tabular-nums}
.hi{color:#7ee2b8}
.ttl{max-width:520px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
img.th{width:44px;height:44px;object-fit:cover;border-radius:5px;background:#1c2333}
.tag{display:inline-block;background:#1a2233;border:1px solid #263149;border-radius:4px;
padding:0 5px;margin:1px 3px 1px 0;font-size:11px;color:#9fb3ff}
.info{color:#7b849b;font-size:12px;margin:6px 0}
a{color:#7ea6ff;text-decoration:none}
</style></head><body>
<header><h1>本子热度统计库</h1><span class="info" id="upd">加载中…</span></header>
<div class="tabs" id="tabs">
  <div class="tab on" data-t="ov">总览</div>
  <div class="tab" data-t="gal">E-H 画廊</div>
  <div class="tab" data-t="alb">JM 专辑</div>
  <div class="tab" data-t="etag">E-H 标签</div>
  <div class="tab" data-t="jtag">JM 标签</div>
  <div class="tab" data-t="cat">分类 / 作者</div>
  <div class="tab" data-t="tr">趋势</div>
</div>

<div class="panel on" id="p-ov"><div class="kpis" id="kpis"></div>
  <h3 style="font-size:14px;color:#9fb3ff">E-H 热度 TOP 8</h3><table id="t-ov-eh"></table>
  <h3 style="font-size:14px;color:#9fb3ff;margin-top:20px">JM 热度 TOP 8</h3><table id="t-ov-jm"></table>
</div>

<div class="panel" id="p-gal">
  <div class="bar"><input id="q-gal" placeholder="搜索标题 / 标签…">
    <select id="s-gal"><option value="heat">按热度</option><option value="favs">按收藏</option>
    <option value="rating">按评分</option><option value="pages">按页数</option><option value="new">按最新</option></select>
    <button id="d-gal" onclick="flip('gal')">↓ 降序</button>
    <button onclick="loadGal(1)">搜索</button><span class="info" id="i-gal"></span></div>
  <table id="t-gal"></table><div class="bar" id="pg-gal"></div></div>

<div class="panel" id="p-alb">
  <div class="bar"><input id="q-alb" placeholder="搜索名称 / 作者 / 标签…">
    <select id="s-alb"><option value="heat">按热度</option><option value="views">按浏览</option>
    <option value="likes">按点赞</option><option value="comments">按评论</option><option value="new">按最新</option></select>
    <button id="d-alb" onclick="flip('alb')">↓ 降序</button>
    <button onclick="loadAlb(1)">搜索</button><span class="info" id="i-alb"></span></div>
  <table id="t-alb"></table><div class="bar" id="pg-alb"></div></div>

<div class="panel" id="p-etag">
  <div class="bar"><input id="q-etag" placeholder="搜索标签 / 中文…">
    <select id="s-etag"><option value="heat">按热度</option><option value="n">按数量</option>
    <option value="favs">按收藏</option><option value="rating">按均分</option></select>
    <select id="ns-etag"><option value="">全部命名空间</option></select>
    <button id="d-etag" onclick="flip('etag')">↓ 降序</button>
    <button onclick="loadETag(1)">搜索</button><span class="info" id="i-etag"></span></div>
  <table id="t-etag"></table><div class="bar" id="pg-etag"></div></div>

<div class="panel" id="p-jtag">
  <div class="bar"><input id="q-jtag" placeholder="搜索标签…">
    <select id="s-jtag"><option value="heat">按热度</option><option value="n">按数量</option>
    <option value="likes">按点赞</option><option value="views">按浏览</option></select>
    <button id="d-jtag" onclick="flip('jtag')">↓ 降序</button>
    <button onclick="loadJTag(1)">搜索</button><span class="info" id="i-jtag"></span></div>
  <table id="t-jtag"></table><div class="bar" id="pg-jtag"></div></div>

<div class="panel" id="p-cat"><div id="cat-wrap"></div></div>
<div class="panel" id="p-tr"><table id="t-tr"></table></div>

<script>
const $ = s => document.querySelector(s);
const fmt = n => (n==null?'-':Number(n).toLocaleString());
function table(el, head, rows){
  el.innerHTML = '<tr>' + head.map(h=>`<th>${h}</th>`).join('') + '</tr>' +
    rows.map(r=>'<tr>'+r.map(c=>`<td>${c}</td>`).join('')+'</tr>').join('');
}
function pager(el, total, page, size, fn){
  const pages = Math.max(1, Math.ceil(total/size));
  el.innerHTML = `<button onclick="${fn}(${page-1})" ${page<=1?'disabled':''}>上一页</button>
    <span class="info">共 ${fmt(total)} 条 · 第 ${page}/${pages} 页</span>
    <button onclick="${fn}(${page+1})" ${page>=pages?'disabled':''}>下一页</button>`;
}
async function j(u){ const r = await fetch(u); return r.json(); }

async function loadOv(){
  const d = await j('/api/overview');
  $('#upd').textContent = '更新 ' + d.updated + ' · 统计库 ' + (d.stats.built||'');
  $('#kpis').innerHTML = [
    ['E-H 画廊', fmt(d.eh.total)], ['E-H 有收藏数', fmt(d.eh.favs)],
    ['JM 专辑', fmt(d.jm.total)], ['JM 有详情', fmt(d.jm.details)],
    ['E-H 标签', fmt(d.stats.et)], ['JM 标签', fmt(d.stats.jt)],
  ].map(([k,v])=>`<div class="card"><b>${v}</b><span>${k}</span></div>`).join('');
  table($('#t-ov-eh'), ['#','','热度','收藏','评分','页','标题'], d.top_eh.map((r,i)=>
    [i+1, (r.thumb ? `<img class="th" loading="lazy" src="${r.thumb}" onerror="this.style.visibility='hidden'">` : ''),
     `<span class="hi">${r.heat}</span>`, fmt(r.favs), r.rating, r.filecount,
     `<a class="ttl" target="_blank" href="https://e-hentai.org/g/${r.gid}/">${r.title||''}</a>`]));
  table($('#t-ov-jm'), ['#','热度','浏览','点赞','页','名称'], d.top_jm.map((r,i)=>
    [i+1, `<span class="hi">${r.heat}</span>`, fmt(r.views), fmt(r.likes), '',
     `<a class="ttl" target="_blank" href="https://18comic.vip/album/${r.album_id}/">${r.name||''}</a>`]));
}

async function loadGal(page){
  const q = encodeURIComponent($('#q-gal').value||''), s = $('#s-gal').value;
  const d = await j(`/api/gallery?page=${page}&size=50&q=${q}&sort=${s}&dir=${DIR.gal}`);
  $('#i-gal').textContent = '共 ' + fmt(d.total) + ' 条';
  table($('#t-gal'), ['#','','热度','收藏','评分','页','标题'], d.rows.map((r,i)=>
    [`${(d.page-1)*d.size+i+1}`,
     (r.thumb ? `<img class="th" loading="lazy" src="${r.thumb}" onerror="this.style.visibility='hidden'">` : ''),
     `<span class="hi">${r.heat}</span>`, fmt(r.favs), r.rating, r.filecount,
     `<a class="ttl" target="_blank" href="https://e-hentai.org/g/${r.gid}/${r.token}/">${r.title||''}</a>`]));
  pager($('#pg-gal'), d.total, d.page, d.size, 'loadGal');
}

async function loadAlb(page){
  const q = encodeURIComponent($('#q-alb').value||''), s = $('#s-alb').value;
  const d = await j(`/api/album?page=${page}&size=50&q=${q}&sort=${s}&dir=${DIR.alb}`);
  $('#i-alb').textContent = '共 ' + fmt(d.total) + ' 条';
  table($('#t-alb'), ['#','','热度','浏览','点赞','评论','页','名称'], d.rows.map((r,i)=>
    [`${(d.page-1)*d.size+i+1}`,
     `<img class="th" loading="lazy" src="https://cdn-msp.jmapiproxy3.cc/media/albums/${r.album_id}_3x4.jpg" onerror="this.style.visibility='hidden'">`,
     `<span class="hi">${r.heat}</span>`, fmt(r.views), fmt(r.likes), fmt(r.comments), r.page_count,
     `<a class="ttl" target="_blank" href="https://18comic.vip/album/${r.album_id}/">${r.name||''}</a>`]));
  pager($('#pg-alb'), d.total, d.page, d.size, 'loadAlb');
}

async function loadETag(page){
  const q = encodeURIComponent($('#q-etag').value||''), s=$('#s-etag').value, ns=$('#ns-etag').value;
  const d = await j(`/api/eh_tag?page=${page}&size=50&q=${q}&sort=${s}&ns=${encodeURIComponent(ns)}&dir=${DIR.etag}`);
  $('#i-etag').textContent = '共 ' + fmt(d.total) + ' 个标签';
  if(!$('#ns-etag').dataset.once){
    d.ns.forEach(r=>{ const o=document.createElement('option'); o.value=r.ns;
      o.textContent=`${r.ns} (${r.g} 次)`; $('#ns-etag').appendChild(o); });
    $('#ns-etag').dataset.once='1';
  }
  table($('#t-etag'), ['#','标签','中文','画廊数','收藏合计','均分','页均','热度'], d.rows.map((r,i)=>
    [`${(d.page-1)*d.size+i+1}`, `<span class="tag">${r.ns}:${r.tag}</span>`, r.zh||'',
     fmt(r.n), fmt(r.favs), r.avg_rating, r.avg_pages, `<span class="hi">${r.heat}</span>`]));
  pager($('#pg-etag'), d.total, d.page, d.size, 'loadETag');
}

async function loadJTag(page){
  const q = encodeURIComponent($('#q-jtag').value||''), s=$('#s-jtag').value;
  const d = await j(`/api/jm_tag?page=${page}&size=50&q=${q}&sort=${s}&dir=${DIR.jtag}`);
  $('#i-jtag').textContent = '共 ' + fmt(d.total) + ' 个标签';
  table($('#t-jtag'), ['#','标签','专辑数','浏览合计','点赞合计','评论合计','热度'], d.rows.map((r,i)=>
    [`${(d.page-1)*d.size+i+1}`, `<span class="tag">${r.tag}</span>`, fmt(r.n),
     fmt(r.views), fmt(r.likes), fmt(r.comments), `<span class="hi">${r.heat}</span>`]));
  pager($('#pg-jtag'), d.total, d.page, d.size, 'loadJTag');
}

async function loadCat(){
  const d = await j('/api/cats');
  let h = '<h3 style="font-size:14px;color:#9fb3ff">E-H 分类</h3>';
  h += '<table><tr><th>分类</th><th>数量</th><th>收藏合计</th><th>均分</th><th>热度</th></tr>' +
    d.eh.map(r=>`<tr><td>${r.category}</td><td class="num">${fmt(r.n)}</td>
      <td class="num">${fmt(r.favs)}</td><td class="num">${r.avg_rating}</td>
      <td class="num hi">${r.heat}</td></tr>`).join('') + '</table>';
  h += '<h3 style="font-size:14px;color:#9fb3ff;margin-top:20px">E-H 上传者 TOP</h3>';
  h += '<table><tr><th>上传者</th><th>画廊数</th><th>收藏合计</th><th>热度</th></tr>' +
    d.uploader.slice(0,50).map(r=>`<tr><td>${r.uploader}</td><td class="num">${fmt(r.n)}</td>
      <td class="num">${fmt(r.favs)}</td><td class="num hi">${r.heat}</td></tr>`).join('') + '</table>';
  h += '<h3 style="font-size:14px;color:#9fb3ff;margin-top:20px">JM 作者 TOP（按点赞合计）</h3>';
  h += '<table><tr><th>作者</th><th>专辑数</th><th>浏览合计</th><th>点赞合计</th><th>热度</th></tr>' +
    d.author.slice(0,50).map(r=>`<tr><td>${r.author}</td><td class="num">${fmt(r.n)}</td>
      <td class="num">${fmt(r.views)}</td><td class="num">${fmt(r.likes)}</td>
      <td class="num hi">${r.heat}</td></tr>`).join('') + '</table>';
  $('#cat-wrap').innerHTML = h;
}

async function loadTr(){
  const d = await j('/api/trend');
  const max = Math.max(1, ...d.eh_daily.map(r=>r.n));
  $('#t-tr').innerHTML = '<tr><th>日期</th><th>新增画廊</th><th>分布</th></tr>' +
    d.eh_daily.map(r=>`<tr><td>${r.d}</td><td class="num">${fmt(r.n)}</td>
      <td><div style="height:10px;width:${Math.round(r.n/max*420)}px;background:#2b6cb0;border-radius:3px"></div></td></tr>`).join('');
}

const DIR = {gal:'desc', alb:'desc', etag:'desc', jtag:'desc'};
function flip(k){
  DIR[k] = DIR[k]==='desc' ? 'asc' : 'desc';
  const b = document.getElementById('d-'+k);
  if(b) b.textContent = (DIR[k]==='desc' ? '↓ 降序' : '↑ 升序');
  ({gal:loadGal, alb:loadAlb, etag:loadETag, jtag:loadJTag})[k](1);
}
const init = {ov:loadOv, gal:()=>loadGal(1), alb:()=>loadAlb(1), etag:()=>loadETag(1),
              jtag:()=>loadJTag(1), cat:loadCat, tr:loadTr};
document.querySelectorAll('.tab').forEach(t=>t.onclick=()=>{
  document.querySelectorAll('.tab').forEach(x=>x.classList.remove('on'));
  document.querySelectorAll('.panel').forEach(x=>x.classList.remove('on'));
  t.classList.add('on'); $('#p-'+t.dataset.t).classList.add('on');
  init[t.dataset.t]();
});
['q-gal','q-alb','q-etag','q-jtag'].forEach(id=>{
  document.getElementById(id).addEventListener('keydown', e=>{
    if(e.key==='Enter') init[id.slice(2)]();
  });
});
loadOv();
</script></body></html>"""


def make_handler(args):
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
                if path == "/api/overview":
                    return self._send(json.dumps(api_overview(), ensure_ascii=False).encode())
                if path == "/api/gallery":
                    return self._send(json.dumps(api_gallery(p), ensure_ascii=False).encode())
                if path == "/api/album":
                    return self._send(json.dumps(api_album(p), ensure_ascii=False).encode())
                if path == "/api/eh_tag":
                    return self._send(json.dumps(api_eh_tag(p), ensure_ascii=False).encode())
                if path == "/api/jm_tag":
                    return self._send(json.dumps(api_jm_tag(p), ensure_ascii=False).encode())
                if path == "/api/cats":
                    return self._send(json.dumps(api_cats(), ensure_ascii=False).encode())
                if path == "/api/trend":
                    return self._send(json.dumps(api_trend(), ensure_ascii=False).encode())
                if path == "/monitor.json":
                    body = open(MON, "rb").read() if os.path.exists(MON) else b"{}"
                    return self._send(body)
                if path == "/monitor":
                    return self._send(MONITOR_PAGE.encode(), "text/html; charset=utf-8")
                self._send(b'{"error":"not found"}', code=404)
            except Exception as e:
                self._send(json.dumps({"error": str(e)[:200]}).encode(), code=500)

        def log_message(self, *a):
            pass
    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8770)
    a = ap.parse_args()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(a))
    print(f"[dashboard] http://127.0.0.1:{a.port}/", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
