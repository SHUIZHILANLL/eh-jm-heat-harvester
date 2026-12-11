# -*- coding: utf-8 -*-
"""
本地动态报表服务：浏览器打开 http://127.0.0.1:8770/ ，页面自动刷新，永远是库里的最新数据

为什么需要它：
  report.html 是静态文件，生成后就固定了；采集在跑，页面不会自己变。
  这个服务每次请求（或间隔到期）重新渲染报表，并注入 <meta refresh>，
  所以浏览器挂着就能看到数据在长。

用法：
    python report_server.py                 # http://127.0.0.1:8770/
    python report_server.py --port 8899 --interval 15
    python report_server.py --site eh       # 只看 E-H
"""
import argparse
import os
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = {}          # site -> (ts, bytes)
TTL = 8.0           # 秒：同一份报表 8 秒内复用，避免每次刷新都重算


MONITOR_HTML = """<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta http-equiv="refresh" content="5"><title>采集监控</title><style>
*{box-sizing:border-box}body{margin:0;background:#0b0e13;color:#e6e6e6;
font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
h1{font-size:17px;margin:0;padding:18px 24px 4px}
.sub{color:#8b93a7;font-size:12px;padding:0 24px 14px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;padding:0 24px}
.card{background:#141a24;border:1px solid #222b3a;border-radius:10px;padding:12px 14px}
.card b{display:block;font-size:22px;color:#7ee2b8}
.card span{color:#8b93a7;font-size:12px}
.card.warn b{color:#ffb86b}
h2{font-size:14px;color:#9fb3ff;margin:24px 24px 8px}
table{width:calc(100% - 48px);margin:0 24px;border-collapse:collapse;font-size:13px}
th,td{padding:6px 9px;border-bottom:1px solid #1c2331;text-align:left}
th{color:#8b93a7;font-weight:500;font-size:12px}
.ok{color:#7ee2b8}.bad{color:#ff7a7a}.warnc{color:#ffb86b}
pre{margin:8px 24px;color:#8b93a7;font-size:12px}
</style></head><body>
<h1>采集监控</h1><div class="sub">每 5 秒自动刷新 · 数据源 monitor.json</div>
<div class="grid" id="kpi"></div>
<h2>通道</h2><table id="lanes"></table>
<h2>端口</h2><table id="ports"></table>
<h2>事件</h2><table id="events"></table>
<pre id="raw"></pre>
<script>
fetch('monitor.json?_=' + Date.now()).then(r => r.json()).then(d => {
  const s = d.stats || {}, rt = d.rate_per_s || {};
  const kpi = [
    ['E-H 画廊', (s.eh_total||0).toLocaleString(), ''],
    ['E-H 收藏数', (s.eh_favs||0).toLocaleString(), ''],
    ['待补 favcount', (s.eh_pending||0).toLocaleString(), (s.eh_pending||0) > 3000 ? 'warn' : ''],
    ['E-H 游标', s.eh_cursor || '-', ''],
    ['JM 专辑', (s.jm_total||0).toLocaleString(), ''],
    ['JM 有详情', (s.jm_detail||0).toLocaleString(), ''],
    ['列表速率', (rt.eh_total||0).toFixed(1) + '/s', ''],
    ['收藏速率', (rt.eh_favs||0).toFixed(1) + '/s', ''],
  ];
  document.getElementById('kpi').innerHTML = kpi.map(([k,v,c]) =>
    `<div class="card ${c}"><b>${v}</b><span>${k}</span></div>`).join('');

  document.getElementById('lanes').innerHTML =
    '<tr><th>通道</th><th>说明</th><th>存活</th><th>重启次数</th></tr>' +
    Object.entries(d.lanes||{}).map(([k,v]) =>
      `<tr><td>${k}</td><td>${v.desc||''}</td><td class="${v.alive?'ok':'bad'}">${v.alive?'运行':'停止'}</td><td>${v.restarts}</td></tr>`).join('');

  const ports = Object.entries(d.ports||{});
  document.getElementById('ports').innerHTML = ports.length
    ? '<tr><th>端口</th><th>状态</th></tr>' + ports.map(([p,v]) =>
        `<tr><td>${p}</td><td class="${v==='ok'?'ok':'bad'}">${v}</td></tr>`).join('')
    : '<tr><td colspan=2>尚未探测</td></tr>';

  document.getElementById('events').innerHTML =
    '<tr><th>时间</th><th>级别</th><th>事件</th></tr>' +
    (d.events||[]).slice().reverse().map(e =>
      `<tr><td>${(e.t||'').slice(11)}</td><td class="${e.level==='warn'?'warnc':'ok'}">${e.level}</td><td>${e.msg}</td></tr>`).join('');

  document.getElementById('raw').textContent = '最后更新 ' + (d.updated||'') + ' · 轮次 ' + (d.round||0);
}).catch(e => { document.getElementById('raw').textContent = '读取 monitor.json 失败: ' + e; });
</script></body></html>"""


def build(site="both", top=60):
    cache_key = (site, top)
    ts, data = CACHE.get(cache_key, (0, None))
    if data and time.time() - ts < TTL:
        return data

    out = os.path.join(HERE, "_live.html")
    cmd = [sys.executable, os.path.join(HERE, "report.py"),
           "--site", site, "--out", out, "--top", str(top)]
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=HERE, timeout=120)
    if r.returncode != 0 or not os.path.exists(out):
        err = (r.stderr or r.stdout or "unknown")[-800:]
        return ("<!doctype html><meta charset='utf-8'><h1>报表生成失败</h1><pre>"
                + err + "</pre>").encode("utf-8")

    with open(out, "rb") as f:
        data = f.read()
    CACHE[cache_key] = (time.time(), data)
    return data


def inject_refresh(html_bytes, interval):
    meta = (f'<meta http-equiv="refresh" content="{interval}">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">').encode("utf-8")
    marker = b"<style>"
    i = html_bytes.find(marker)
    if i > 0:
        return html_bytes[:i] + meta + html_bytes[i:]
    return html_bytes[:6] + meta + html_bytes[6:]


def make_handler(args):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/monitor":
                body = MONITOR_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/monitor.json":
                p = os.path.join(HERE, "monitor.json")
                body = open(p, "rb").read() if os.path.exists(p) else b"{}"
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            site = args.site
            if path.startswith("/eh"):
                site = "eh"
            elif path.startswith("/jm"):
                site = "jm"
            elif path not in ("/", "/index.html"):
                self.send_error(404)
                return
            try:
                body = inject_refresh(build(site, args.top), args.interval)
            except Exception as e:
                body = f"<h1>500</h1><pre>{e}</pre>".encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *a):
            print(f"[{time.strftime('%H:%M:%S')}] {self.address_string()} {fmt % a}", flush=True)

    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--interval", type=int, default=30, help="页面自动刷新秒数")
    ap.add_argument("--site", default="both", choices=["both", "eh", "jm"])
    ap.add_argument("--top", type=int, default=60)
    a = ap.parse_args()

    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(a))
    print(f"[report_server] http://127.0.0.1:{a.port}/  (每 {a.interval}s 自动刷新, site={a.site})", flush=True)
    print(f"[report_server] /eh 只看 E-H，/jm 只看 JM", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        srv.shutdown()


if __name__ == "__main__":
    main()
