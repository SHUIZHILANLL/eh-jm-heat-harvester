# -*- coding: utf-8 -*-
"""
数据入库入口：把新数据推进 union.db

三种用法：
  1) CLI 导入文件：   python ingest.py --file new.jsonl          （也支持 .csv）
  2) 目录投放：       python ingest.py --watch-inbox             （每 30 秒扫 inbox/）
  3) 被服务调用：     union_server 的 POST /api/ingest

统一记录格式（JSONL 每行一条，或 CSV 一行一条）：
{
  "site": "eh" | "jm" | "other",
  "site_id": "12345",
  "title": "作品标题",
  "pages": 42,
  "posted": 1765000000,          // unix 秒，没有就 0
  "favs": 1234, "views": 0, "likes": 0, "comments": 0, "rating": 4.5,
  "heat": 8.1,                   // 可缺省，缺省用已有热度
  "url": "https://...", "cover": "https://...",
  "tags": ["female:big breasts", "language:chinese"],   // 或 "a|b|c"
  "authors": ["作者A"]            // 可缺省
}

行为：
  - 以 (site, site_id) 为准：已存在就更新指标，不存在就新建 work + work_site
  - 标题做归一化后若命中已有作品，尝试合并到同一 work（跨站合并）
  - 写 ingest_log，便于追溯
"""
import argparse
import csv
import json
import os
import re
import sqlite3
import sys
import time
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "union.db")
INBOX = os.path.join(HERE, "inbox")
BRACKET = re.compile(r"\[[^\]]*\]|\([^)]*\)|\{[^}]*\}|（[^）]*）|【[^】]*】")


def norm_title(t):
    if not t:
        return ""
    t = unicodedata.normalize("NFKC", t).lower()
    t = BRACKET.sub(" ", t)
    return re.sub(r"[^\w\u3040-\u30ff\u4e00-\u9fff]+", "", t)


def parse_tags(v):
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    if not v:
        return []
    return [x.strip() for x in re.split(r"[|,，]", str(v)) if x.strip()]


def parse_authors(v):
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    if not v:
        return []
    return [x.strip() for x in re.split(r"[,|，]", str(v)) if x.strip()]


def ingest(records, source="cli", db=DB):
    con = sqlite3.connect(db, timeout=60)
    con.execute("PRAGMA busy_timeout=60000")
    new = upd = merged = 0
    for r in records:
        site = (r.get("site") or "other").strip()
        sid = str(r.get("site_id") or r.get("id") or "").strip()
        title = (r.get("title") or "").strip()
        if not title and not sid:
            continue
        # 1) 已有 work_site？
        wid = None
        if sid:
            row = con.execute("SELECT work_id FROM work_site WHERE site=? AND site_id=?",
                              (site, sid)).fetchone()
            wid = row[0] if row else None
        # 2) 按归一化标题找（跨站合并）
        if wid is None:
            nt = norm_title(title)
            if nt:
                row = con.execute(
                    "SELECT work_id FROM work WHERE norm_title=?", (nt,)).fetchone()
                if row:
                    wid = row[0]
                    merged += 1

        pages = int(r.get("pages") or 0)
        posted = int(r.get("posted") or 0)
        favs = int(r.get("favs") or 0)
        views = int(r.get("views") or 0)
        likes = int(r.get("likes") or 0)
        comments = int(r.get("comments") or 0)
        rating = float(r.get("rating") or 0)
        heat = float(r.get("heat") or 0)

        if wid is None:
            wid = con.execute("SELECT IFNULL(MAX(work_id),0)+1 FROM work").fetchone()[0]
            con.execute(
                "INSERT INTO work(work_id,title,norm_title,pages,posted,eh_gid,jm_id,cover,"
                "title_eh,title_jm,favs,views,likes,comments,rating,heat,n_sites) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
                (wid, title, norm_title(title), pages, posted,
                 int(sid) if site == "eh" and sid.isdigit() else None,
                 int(sid) if site == "jm" and sid.isdigit() else None,
                 r.get("cover") or "", title if site == "eh" else None,
                 title if site == "jm" else None,
                 favs, views, likes, comments, rating, heat))
            new += 1
        else:
            con.execute(
                "UPDATE work SET favs=MAX(favs,?), views=MAX(views,?), likes=MAX(likes,?), "
                "comments=MAX(comments,?), rating=MAX(rating,?), heat=MAX(heat,?) WHERE work_id=?",
                (favs, views, likes, comments, rating, heat, wid))
            upd += 1

        con.execute(
            "INSERT OR REPLACE INTO work_site VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
            (wid, site, sid, title, r.get("url") or "", r.get("cover") or "", pages, posted,
             favs, views, likes, comments, rating, heat))
        con.execute("UPDATE work SET n_sites=(SELECT COUNT(*) FROM work_site WHERE work_id=?) "
                    "WHERE work_id=?", (wid, wid))

        for t in parse_tags(r.get("tags")):
            ns = "jm" if (site == "jm" and ":" not in t) else ("other" if ":" not in t else None)
            if ":" in t:
                ns2, tg = t.split(":", 1)
            else:
                ns2, tg = ns, t
            con.execute("INSERT OR IGNORE INTO work_tag VALUES(?,?,?)", (wid, ns2, tg))
        for a in parse_authors(r.get("authors")):
            con.execute("INSERT OR IGNORE INTO work_author VALUES(?,?,?)",
                        (wid, a, "author" if site == "jm" else "artist"))

    con.execute("INSERT INTO ingest_log(ts,source,rows,note) VALUES(?,?,?,?)",
                (time.strftime("%Y-%m-%d %H:%M:%S"), source, len(records),
                 f"new {new} / upd {upd} / merged {merged}"))
    con.commit()
    con.close()
    return {"new": new, "updated": upd, "merged": merged}


def read_file(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".jsonl":
        return [json.loads(l) for l in open(path, encoding="utf-8-sig") if l.strip()]
    if ext == ".json":
        data = json.load(open(path, encoding="utf-8"))
        return data if isinstance(data, list) else data.get("items", [])
    if ext == ".csv":
        return list(csv.DictReader(open(path, encoding="utf-8-sig")))
    raise ValueError(f"不支持的文件类型: {ext}")


def watch_inbox(interval=30):
    os.makedirs(INBOX, exist_ok=True)
    done = os.path.join(INBOX, "done")
    os.makedirs(done, exist_ok=True)
    print(f"[inbox] 监听 {INBOX}（每 {interval} 秒）", flush=True)
    while True:
        for fn in os.listdir(INBOX):
            p = os.path.join(INBOX, fn)
            if not os.path.isfile(p) or not fn.lower().endswith((".jsonl", ".json", ".csv")):
                continue
            try:
                res = ingest(read_file(p), source=f"inbox:{fn}")
                os.replace(p, os.path.join(done, fn))
                print(f"[inbox] {fn} → {res}", flush=True)
            except Exception as e:
                print(f"[inbox] {fn} 失败: {e}", flush=True)
        time.sleep(interval)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=None)
    ap.add_argument("--watch-inbox", action="store_true")
    ap.add_argument("--interval", type=int, default=30)
    a = ap.parse_args()
    if a.watch_inbox:
        watch_inbox(a.interval)
    elif a.file:
        print(ingest(read_file(a.file), source=f"cli:{os.path.basename(a.file)}"))
    else:
        print(__doc__)
