# -*- coding: utf-8 -*-
"""
标签索引层：把 gallery.tags 拆成可查询的关系表，然后按标签做热度聚合

为什么需要它：
  gallery.tags 只是 "ns:tag | ns:tag" 的字符串，没法按标签聚合、
  没法算"哪个 tag 最热"、没法做共现推荐。这一层把它规范化。

命令：
    python tag_index.py build                      # 建/重建标签索引
    python tag_index.py top --ns female --top 20   # 按热度排 tag
    python tag_index.py top --min-g 3              # 至少出现在 3 个画廊里
    python tag_index.py co --tag "female:big breasts"   # 共现推荐
    python tag_index.py gid 4388243                # 某个画廊的标签
    python tag_index.py zh                         # 载入中文翻译库(可选)
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "eh.db")
ZH_FILE = os.path.join(HERE, "db.text.json")

DDL = """
CREATE TABLE IF NOT EXISTS gallery_tag(
  gid INTEGER, ns TEXT, tag TEXT,
  PRIMARY KEY(gid, ns, tag));
CREATE INDEX IF NOT EXISTS idx_gt_tag ON gallery_tag(ns, tag);
CREATE INDEX IF NOT EXISTS idx_gt_gid ON gallery_tag(gid);
CREATE TABLE IF NOT EXISTS tag_ns(
  ns TEXT, tag TEXT, zh TEXT,
  PRIMARY KEY(ns, tag));
"""

# EhTagTranslation 库没下载时的兜底：只翻译命名空间，够看懂排行
NS_ZH = {
    "language": "语言", "artist": "画师", "group": "社团", "parody": "原作",
    "character": "角色", "female": "女性", "male": "男性", "mixed": "混合",
    "other": "其他", "location": "场景", "cosplayer": "Coser", "reclass": "重分类",
    "temp": "临时", "category": "分类", "rows": "行", "namespace": "命名空间",
}


def connect(path=DB):
    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row
    c.executescript(DDL)
    return c


def build(con) -> int:
    con.execute("DELETE FROM gallery_tag")
    n = 0
    for row in con.execute("SELECT gid, tags FROM gallery WHERE tags != ''"):
        for t in (row["tags"] or "").split(" | "):
            t = t.strip()
            if ":" not in t:
                continue
            ns, tag = t.split(":", 1)
            con.execute(
                "INSERT OR IGNORE INTO gallery_tag(gid,ns,tag) VALUES(?,?,?)",
                (row["gid"], ns.strip(), tag.strip()),
            )
            n += 1
    con.commit()
    return n


def load_zh(con, path=ZH_FILE):
    """载入 EhTagTranslation 的 db.text.json

    实际结构（v7）：
      {"version":7,"head":{...},"data":[
          {"namespace":"female","frontMatters":{...},"count":N,
           "data":{"big breasts":{"name":"巨乳","intro":"..."}, ...}},
          {"namespace":"rows","data":{"female":{"name":"女性"}, ...}}  # 命名空间自身的中文名
      ]}
    """
    if not os.path.exists(path):
        print(f"[zh] 没有 {path}")
        print("     下载：https://github.com/EhTagTranslation/Database/releases/latest/download/db.text.json")
        print("     没有它也能用，只是标签显示英文原名")
        return 0

    with open(path, encoding="utf-8") as f:
        d = json.load(f)

    out = []
    for block in d.get("data", []):
        ns = block.get("namespace")
        payload = block.get("data") or {}
        if not isinstance(payload, dict):
            continue
        if ns == "rows":                     # 这是"命名空间 → 中文名"的索引
            for k, v in payload.items():
                name = v.get("name") if isinstance(v, dict) else str(v)
                if name:
                    NS_ZH[k] = name
            continue
        for tag, info in payload.items():
            zh = info.get("name") if isinstance(info, dict) else str(info)
            if ns and zh:
                out.append((ns, str(tag), str(zh)))

    con.executemany("INSERT OR REPLACE INTO tag_ns(ns,tag,zh) VALUES(?,?,?)", out)
    con.commit()
    return len(out)


def zh_of(con, ns, tag):
    r = con.execute("SELECT zh FROM tag_ns WHERE ns=? AND tag=?", (ns, tag)).fetchone()
    if r and r["zh"]:
        return r["zh"]
    return f"{NS_ZH.get(ns, ns)}:{tag}"


def gallery_rows(con):
    return con.execute(
        "SELECT gid, favs, rating, filecount, torrents, posted FROM gallery"
    ).fetchall()


def heat_of(r):
    from eh_crawler import heat
    return heat(r["favs"] or 0, r["rating"] or 0, r["filecount"] or 0,
                r["torrents"] or 0, r["posted"] or 0)


def top_tags(con, ns=None, top=20, min_g=1, key="heat"):
    """按标签聚合热度：出现在哪些画廊、合计收藏、平均评分、合计热度"""
    rows = {r["gid"]: r for r in gallery_rows(con)}
    hsum = {gid: heat_of(r) for gid, r in rows.items()}

    sql = "SELECT ns, tag, gid FROM gallery_tag"
    args = ()
    if ns:
        sql += " WHERE ns=?"
        args = (ns,)

    agg = {}
    for r in con.execute(sql, args):
        k = (r["ns"], r["tag"])
        a = agg.setdefault(k, {"n": 0, "fav": 0, "rt": 0.0, "hs": 0.0, "gids": []})
        g = r["gid"]
        if g in rows:
            a["n"] += 1
            a["fav"] += rows[g]["favs"] or 0
            a["rt"] += rows[g]["rating"] or 0
            a["hs"] += hsum[g]
            a["gids"].append(g)

    items = [(k, v) for k, v in agg.items() if v["n"] >= min_g]
    idx = {"heat": 4, "fav": 1, "count": 0, "rating": 2}[key]
    items.sort(key=lambda kv: (kv[1]["hs"], kv[1]["fav"], kv[1]["n"]), reverse=True)
    if key != "heat":
        items.sort(key=lambda kv: kv[1][{"fav": "fav", "count": "n", "rating": "rt"}.get(key, "hs")],
                   reverse=True)
    return items[:top]


def cooccur(con, ns, tag, top=10):
    """和某标签同时出现的标签 —— 用来做相关推荐 / 找同类"""
    gids = [r["gid"] for r in con.execute(
        "SELECT gid FROM gallery_tag WHERE ns=? AND tag=?", (ns, tag))]
    if not gids:
        return []
    q = ",".join("?" * len(gids))
    rows = con.execute(
        f"""SELECT ns, tag, COUNT(*) n FROM gallery_tag
            WHERE gid IN ({q}) AND NOT (ns=? AND tag=?)
            GROUP BY ns, tag ORDER BY n DESC LIMIT ?""",
        (*gids, ns, tag, top),
    ).fetchall()
    return rows


def show_tags(con, gid):
    rows = con.execute(
        "SELECT ns, tag FROM gallery_tag WHERE gid=? ORDER BY ns, tag", (gid,)).fetchall()
    title = con.execute("SELECT title FROM gallery WHERE gid=?", (gid,)).fetchone()
    if title:
        print(f"\n{gid}  {(title['title'] or '')[:70]}")
    cur_ns = None
    for r in rows:
        if r["ns"] != cur_ns:
            cur_ns = r["ns"]
            print(f"  [{NS_ZH.get(cur_ns, cur_ns)}]")
        print(f"      {r['tag']:<38}{zh_of(con, r['ns'], r['tag'])}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["build", "top", "co", "gid", "zh", "ns"])
    ap.add_argument("--db", default=DB)
    ap.add_argument("--ns", default=None)
    ap.add_argument("--tag", default=None)
    ap.add_argument("--gid", type=int, default=None)
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--min-g", type=int, default=1)
    ap.add_argument("--key", default="heat", choices=["heat", "fav", "count", "rating"])
    ap.add_argument("--zh-file", default=ZH_FILE)
    a = ap.parse_args()

    con = connect(a.db)

    if a.cmd == "build":
        n = build(con)
        g = con.execute("SELECT COUNT(DISTINCT gid) FROM gallery_tag").fetchone()[0]
        t = con.execute("SELECT COUNT(DISTINCT ns||':'||tag) FROM gallery_tag").fetchone()[0]
        print(f"[build] {g} 个画廊 → {n} 条标签关联，{t} 个不同标签")
        return

    if a.cmd == "zh":
        n = load_zh(con, a.zh_file)
        print(f"[zh] 载入 {n} 条翻译") if n else None
        return

    if a.cmd == "ns":
        for r in con.execute(
            "SELECT ns, COUNT(DISTINCT tag) tags, COUNT(*) n FROM gallery_tag GROUP BY ns ORDER BY n DESC"
        ):
            print(f"  {r['ns']:<12}{NS_ZH.get(r['ns'],''):<6}tag {r['tags']:<5}次 {r['n']}")
        return

    if a.cmd == "gid":
        show_tags(con, a.gid or 0)
        return

    if a.cmd == "co":
        if not a.tag or ":" not in a.tag:
            print("用法: --tag 'female:big breasts'"); sys.exit(2)
        ns, tag = a.tag.split(":", 1)
        rows = cooccur(con, ns, tag, a.top)
        print(f"\n与 [{a.tag}] 共现的标签（按共现次数）:")
        for r in rows:
            print(f"  {r['n']:>3}×  {r['ns']}:{r['tag']:<36}{zh_of(con, r['ns'], r['tag'])}")
        return

    items = top_tags(con, a.ns, a.top, a.min_g, a.key)
    print(f"\n{'标签':<40}{'画廊':>4}{'收藏':>7}{'均分':>7}{'热度':>8}  中文")
    print("-" * 96)
    for (ns, tag), v in items:
        avg = v["rt"] / v["n"] if v["n"] else 0
        print(f"{ns + ':' + tag:<40}{v['n']:>4}{v['fav']:>7}{avg:>7.2f}{v['hs']:>8.2f}  {zh_of(con, ns, tag)}")


if __name__ == "__main__":
    main()
