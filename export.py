# -*- coding: utf-8 -*-
"""
全量导出：E-H / JM 明细 + 标签统计表，UTF-8 BOM（Excel 直接打开不乱码）

用法：
    python export.py                       # 全部导出
    python export.py --site eh             # 只导 E-H
    python export.py --min-favs 20         # 只导收藏≥20 的
    python export.py --tag 純愛            # 按标签单独导一份（JM）
"""
import argparse
import csv
import datetime
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

EH = os.path.join(HERE, "eh.db")
JM = os.path.join(HERE, "jm.db")
ST = os.path.join(HERE, "stats.db")


def w(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        c = csv.writer(f)
        c.writerow(header)
        c.writerows(rows)
    print(f"[+] {os.path.basename(path)}: {len(rows):,} 行")


def d(ts):
    try:
        return datetime.datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


def export_eh(min_favs=0):
    c = sqlite3.connect(EH, timeout=60)
    c.row_factory = sqlite3.Row
    rows = c.execute(
        "SELECT gid,token,title,title_jpn,category,uploader,posted,filecount,"
        "rating,torrents,favs,heat,tags,thumb FROM gallery "
        "WHERE IFNULL(favs,0)>=? ORDER BY IFNULL(heat,0) DESC", (min_favs,)).fetchall()
    c.close()
    out = []
    for i, r in enumerate(rows, 1):
        out.append([i, r["heat"], r["gid"], r["token"], r["title"], r["title_jpn"],
                    r["category"], r["uploader"], d(r["posted"]), r["filecount"],
                    r["rating"], r["torrents"], r["favs"], r["tags"], r["thumb"],
                    f"https://e-hentai.org/g/{r['gid']}/{r['token']}/"])
    w(os.path.join(HERE, "eh_gallery.csv"),
      ["rank", "heat", "gid", "token", "title", "title_jpn", "category", "uploader",
       "posted", "pages", "rating", "torrents", "favs", "tags", "thumb", "url"], out)


def export_jm(min_favs=0):
    c = sqlite3.connect(JM, timeout=60)
    c.row_factory = sqlite3.Row
    rows = c.execute(
        "SELECT album_id,name,authors,tags,category,page_count,views,likes,comments,"
        "heat,pub_date FROM album WHERE IFNULL(likes,0)>=? ORDER BY IFNULL(heat,0) DESC", (min_favs,)).fetchall()
    c.close()
    out = []
    for i, r in enumerate(rows, 1):
        cover = f"https://cdn-msp.jmapiproxy3.cc/media/albums/{r['album_id']}_3x4.jpg"
        out.append([i, r["heat"], r["album_id"], r["name"], r["authors"], r["tags"],
                    r["category"], r["page_count"], r["views"], r["likes"],
                    r["comments"], r["pub_date"], cover,
                    f"https://18comic.vip/album/{r['album_id']}/"])
    w(os.path.join(HERE, "jm_album.csv"),
      ["rank", "heat", "album_id", "name", "authors", "tags", "category", "pages",
       "views", "likes", "comments", "pub_date", "cover", "url"], out)


def export_tags():
    st = sqlite3.connect(ST, timeout=60)
    st.row_factory = sqlite3.Row
    eh = st.execute("SELECT ns,tag,zh,n,favs,avg_rating,avg_pages,heat FROM eh_tag "
                    "ORDER BY heat DESC").fetchall()
    w(os.path.join(HERE, "eh_tags.csv"),
      ["rank", "namespace", "tag", "zh", "galleries", "favs", "avg_rating",
       "avg_pages", "heat"],
      [[i, r["ns"], r["tag"], r["zh"], r["n"], r["favs"], r["avg_rating"],
        r["avg_pages"], r["heat"]] for i, r in enumerate(eh, 1)])
    jm = st.execute("SELECT tag,n,views,likes,comments,heat FROM jm_tag "
                    "ORDER BY heat DESC").fetchall()
    w(os.path.join(HERE, "jm_tags.csv"),
      ["rank", "tag", "albums", "views", "likes", "comments", "heat"],
      [[i, r["tag"], r["n"], r["views"], r["likes"], r["comments"], r["heat"]]
       for i, r in enumerate(jm, 1)])
    st.close()


def export_tag(tag):
    """按单个标签导一份榜单（JM）"""
    c = sqlite3.connect(JM, timeout=60)
    c.row_factory = sqlite3.Row
    rows = c.execute(
        "SELECT a.album_id,a.name,a.authors,a.page_count,a.views,a.likes,a.comments,"
        "a.heat FROM album a JOIN jm_tag t ON t.album_id=a.album_id "
        "WHERE t.tag=? ORDER BY a.heat DESC", (tag,)).fetchall()
    c.close()
    safe = "".join(ch for ch in tag if ch.isalnum() or ch in "-_") or "tag"
    out = []
    for i, r in enumerate(rows, 1):
        out.append([i, r["heat"], r["album_id"], r["name"], r["authors"],
                    r["page_count"], r["views"], r["likes"], r["comments"],
                    f"https://18comic.vip/album/{r['album_id']}/"])
    w(os.path.join(HERE, f"jm_tag_{safe}.csv"),
      ["rank", "heat", "album_id", "name", "authors", "pages", "views", "likes",
       "comments", "url"], out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default="both", choices=["both", "eh", "jm"])
    ap.add_argument("--min-favs", type=int, default=0)
    ap.add_argument("--tag", default=None, help="额外导一份某标签的 JM 榜单")
    a = ap.parse_args()
    if a.site in ("both", "eh"):
        export_eh(a.min_favs)
    if a.site in ("both", "jm"):
        export_jm(a.min_favs)
    if a.site == "both":
        try:
            export_tags()
        except Exception as e:
            print(f"[!] 标签表导出跳过：{e}")
    if a.tag:
        export_tag(a.tag)
