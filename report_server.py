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
