# -*- coding: utf-8 -*-
"""
全量导出：把 E-H / JM 的完整数据导成 CSV（Excel 可直接打开）

因为网页只渲染前几千行（再大浏览器扛不住），真正要全量分析用这个。

用法：
    python export.py                    # 导出 eh_gallery.csv / jm_album.csv
    python export.py --site eh          # 只导 E-H
    python export.py --min-favs 10      # 只导收藏数 >= 10 的
"""
import argparse
import csv
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from eh_crawler import heat as eh_heat      # noqa: E402
from jm_crawler import heat as jm_heat      # noqa: E402


def export_eh(min_favs=0, out="eh_gallery.csv"):
    con = sqlite3.connect(os.path.join(HERE, "eh.db"))
    rows = con.execute(
        "SELECT gid,token,title,title_jpn,category,uploader,posted,filecount,"
        "rating,torrents,favs,tags FROM gallery").fetchall()
    con.close()
    items = []
    for gid, tok, title, tj, cat, up, posted, fc, rt, tr, favs, tags in rows:
        if (favs or 0) < min_favs:
            continue
        h = eh_heat(favs or 0, rt or 0, fc or 0, tr or 0, posted or 0)
        items.append((h, gid, tok, title, tj, cat, up, posted, fc, rt, tr, favs, tags))
    items.sort(reverse=True)
    with open(os.path.join(HERE, out), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["rank", "heat", "gid", "token", "title", "title_jpn", "category",
                    "uploader", "posted", "pages", "rating", "torrents", "favs",
                    "tags", "url"])
        for i, it in enumerate(items, 1):
            h, gid, tok, title, tj, cat, up, posted, fc, rt, tr, favs, tags = it
            w.writerow([i, round(h, 3), gid, tok, title, tj, cat, up, posted,
                        fc, rt, tr, favs, tags,
                        f"https://e-hentai.org/g/{gid}/{tok}/"])
    print(f"[+] {out}: {len(items):,} 条")


def export_jm(min_favs=0, out="jm_album.csv"):
    con = sqlite3.connect(os.path.join(HERE, "jm.db"))
    rows = con.execute(
        "SELECT album_id,name,authors,tags,category,page_count,views,likes,"
        "comments,pub_date FROM album WHERE views > 0").fetchall()
    con.close()
    items = []
    for aid, name, au, tags, cat, pc, v, l, c, pd in rows:
        if (l or 0) < min_favs:
            continue
        h = jm_heat(v or 0, l or 0, c or 0, pd)
        items.append((h, aid, name, au, tags, cat, pc, v, l, c, pd))
    items.sort(reverse=True)
    with open(os.path.join(HERE, out), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["rank", "heat", "album_id", "name", "authors", "tags", "category",
                    "pages", "views", "likes", "comments", "pub_date", "url"])
        for i, it in enumerate(items, 1):
            h, aid, name, au, tags, cat, pc, v, l, c, pd = it
            w.writerow([i, round(h, 3), aid, name, au, tags, cat, pc, v, l, c, pd,
                        f"https://18comic.vip/album/{aid}/"])
    print(f"[+] {out}: {len(items):,} 条")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default="both", choices=["both", "eh", "jm"])
    ap.add_argument("--min-favs", type=int, default=0)
    a = ap.parse_args()
    if a.site in ("both", "eh"):
        export_eh(a.min_favs)
    if a.site in ("both", "jm"):
        export_jm(a.min_favs)
