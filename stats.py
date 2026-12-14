# -*- coding: utf-8 -*-
"""
统计库构建：把明细表聚合成可秒查的统计表

产出 stats.db：
  eh_tag      (ns, tag, zh, n, favs, avg_rating, avg_pages, heat)
  eh_cat      (category, n, favs, avg_rating, heat)
  eh_uploader (uploader, n, favs, heat)
  jm_tag      (tag, n, views, likes, comments, heat)
  jm_cat      (category, n, views, likes, heat)
  jm_author   (author, n, views, likes, heat)
  trend       (day, eh_new, eh_favs_gain, jm_new, jm_detail_gain)

同时给 eh.db / jm.db 补 heat 列，方便 SQL 直接排序。

用法：python stats.py         （可反复跑，全量重建）
"""
import math
import os
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
EH = os.path.join(HERE, "eh.db")
JM = os.path.join(HERE, "jm.db")
ST = os.path.join(HERE, "stats.db")


def eh_heat(favs, rating, pages, torrents, posted, now=None):
    now = now or time.time()
    age = max(0.0, (now - (posted or 0)) / 86400.0) if posted else 0.0
    votes = min(favs or 0, 500)
    bayes = (votes / (votes + 200)) * (rating or 0) + (200 / (votes + 200)) * 7.0
    base = (0.55 * math.log1p(max(favs or 0, 0) * 3)
            + 0.20 * (bayes / 10.0) * math.log1p(max(favs or 0, 0) + 50)
            + 0.15 * math.log1p(max(pages or 0, 0))
            + 0.10 * math.log1p(max(torrents or 0, 0) * 5))
    return base * (1.0 + age / 45.0) ** -1.0


def jm_heat(views, likes, comments, pub_date=None):
    base = (0.45 * math.log1p(max(views or 0, 0))
            + 0.40 * math.log1p(max(likes or 0, 0) * 8)
            + 0.15 * math.log1p(max(comments or 0, 0) * 20))
    age = 0.0
    if pub_date:
        try:
            import datetime
            d = datetime.datetime.strptime(str(pub_date)[:10], "%Y-%m-%d")
            age = max(0.0, (datetime.datetime.now() - d).days)
        except Exception:
            age = 0.0
    return base * (1.0 + age / 90.0) ** -1.0


def ensure_col(con, table, col, typ="REAL"):
    cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
    if col not in cols:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        con.commit()


def build_eh():
    con = sqlite3.connect(EH, timeout=120)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=60000")
    ensure_col(con, "gallery", "heat")
    con.execute("CREATE INDEX IF NOT EXISTS idx_eh_heat ON gallery(heat)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_eh_favs ON gallery(favs)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_eh_posted ON gallery(posted)")

    now = time.time()
    rows = con.execute("SELECT gid,favs,rating,filecount,torrents,posted FROM gallery").fetchall()
    upd = [(round(eh_heat(f, r, p, t, po, now), 4), g) for g, f, r, p, t, po in rows]
    for i in range(0, len(upd), 20000):
        con.executemany("UPDATE gallery SET heat=? WHERE gid=?", upd[i:i+20000])
        con.commit()
    print(f"  eh.gallery: {len(upd):,} 条 heat 已更新")

    # 标签聚合
    tag = {}
    meta = {g: (f, r, p, h) for g, f, r, p, h in
            con.execute("SELECT gid,favs,rating,filecount,heat FROM gallery")}
    for gid, ns, tg in con.execute("SELECT gid,ns,tag FROM gallery_tag"):
        m = meta.get(gid)
        if not m:
            continue
        f, r, p, h = m
        e = tag.setdefault((ns, tg), [0, 0, 0.0, 0, 0.0])
        e[0] += 1
        e[1] += f or 0
        e[2] += r or 0
        e[3] += p or 0
        e[4] += h or 0
    zh = {(ns, tg): z for ns, tg, z in con.execute("SELECT ns,tag,zh FROM tag_ns")}
    cats = {}
    upl = {}
    for cat, n, f, r, h in con.execute(
            "SELECT category, COUNT(*), SUM(favs), AVG(rating), SUM(heat) "
            "FROM gallery GROUP BY category"):
        cats[cat or "-"] = (n, f or 0, r or 0, h or 0)
    for up, n, f, h in con.execute(
            "SELECT uploader, COUNT(*), SUM(favs), SUM(heat) FROM gallery "
            "GROUP BY uploader ORDER BY SUM(favs) DESC LIMIT 3000"):
        upl[up or "-"] = (n, f or 0, h or 0)
    con.close()
    return tag, zh, cats, upl


def build_jm():
    con = sqlite3.connect(JM, timeout=120)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=60000")
    ensure_col(con, "album", "heat")
    con.execute("CREATE INDEX IF NOT EXISTS idx_jm_heat ON album(heat)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_jm_views ON album(views)")
    now_rows = con.execute(
        "SELECT album_id,views,likes,comments,pub_date FROM album").fetchall()
    upd = []
    for aid, v, l, c, pd in now_rows:
        upd.append((round(jm_heat(v, l, c, pd), 4), aid))
    for i in range(0, len(upd), 20000):
        con.executemany("UPDATE album SET heat=? WHERE album_id=?", upd[i:i+20000])
        con.commit()
    print(f"  jm.album: {len(upd):,} 条 heat 已更新")

    meta = {aid: (v or 0, l or 0, c or 0, h or 0) for aid, v, l, c, h in
            con.execute("SELECT album_id,views,likes,comments,heat FROM album")}
    tag = {}
    for aid, tg in con.execute("SELECT album_id,tag FROM jm_tag"):
        m = meta.get(aid)
        if not m:
            continue
        v, l, c, h = m
        e = tag.setdefault(tg, [0, 0, 0, 0, 0.0])
        e[0] += 1
        e[1] += v
        e[2] += l
        e[3] += c
        e[4] += h
    cats = {}
    for cat, n, v, l, h in con.execute(
            "SELECT category, COUNT(*), SUM(views), SUM(likes), SUM(heat) "
            "FROM album GROUP BY category"):
        cats[cat or "-"] = (n, v or 0, l or 0, h or 0)
    authors = {}
    for au, n, v, l, h in con.execute(
            "SELECT authors, COUNT(*), SUM(views), SUM(likes), SUM(heat) FROM album "
            "GROUP BY authors ORDER BY SUM(likes) DESC LIMIT 3000"):
        authors[au or "-"] = (n, v or 0, l or 0, h or 0)
    con.close()
    return tag, cats, authors


def build_trend(eh_con, jm_con):
    """按日统计新增（用 posted / pub_date 近似）"""
    days = {}
    for (posted,) in eh_con.execute("SELECT posted FROM gallery"):
        if not posted:
            continue
        d = time.strftime("%Y-%m-%d", time.localtime(posted))
        days[d] = days.get(d, 0) + 1
    return days


def main():
    t0 = time.time()
    print("构建统计库 …")
    eh_tag, zh, eh_cat, eh_up = build_eh()
    jm_tag, jm_cat, jm_auth = build_jm()

    st = sqlite3.connect(ST)
    st.executescript("""
      DROP TABLE IF EXISTS eh_tag;
      CREATE TABLE eh_tag(ns TEXT, tag TEXT, zh TEXT, n INT, favs INT,
                          avg_rating REAL, avg_pages INT, heat REAL,
                          PRIMARY KEY(ns,tag));
      DROP TABLE IF EXISTS eh_cat;
      CREATE TABLE eh_cat(category TEXT PRIMARY KEY, n INT, favs INT,
                          avg_rating REAL, heat REAL);
      DROP TABLE IF EXISTS eh_uploader;
      CREATE TABLE eh_uploader(uploader TEXT PRIMARY KEY, n INT, favs INT, heat REAL);
      DROP TABLE IF EXISTS jm_tag;
      CREATE TABLE jm_tag(tag TEXT PRIMARY KEY, n INT, views INT, likes INT,
                          comments INT, heat REAL);
      DROP TABLE IF EXISTS jm_cat;
      CREATE TABLE jm_cat(category TEXT PRIMARY KEY, n INT, views INT, likes INT, heat REAL);
      DROP TABLE IF EXISTS jm_author;
      CREATE TABLE jm_author(author TEXT PRIMARY KEY, n INT, views INT, likes INT, heat REAL);
      DROP TABLE IF EXISTS meta;
      CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);
    """)
    st.executemany("INSERT OR REPLACE INTO eh_tag VALUES(?,?,?,?,?,?,?,?)",
                   [(ns, tg, zh.get((ns, tg), ""), v[0], v[1],
                     round(v[2] / v[0], 3) if v[0] else 0,
                     int(v[3] / v[0]) if v[0] else 0, round(v[4], 3))
                    for (ns, tg), v in eh_tag.items()])
    st.executemany("INSERT OR REPLACE INTO eh_cat VALUES(?,?,?,?,?)",
                   [(k, v[0], v[1], round(v[2], 3), round(v[3], 3)) for k, v in eh_cat.items()])
    st.executemany("INSERT OR REPLACE INTO eh_uploader VALUES(?,?,?,?)",
                   [(k, v[0], v[1], round(v[2], 3)) for k, v in eh_up.items()])
    st.executemany("INSERT OR REPLACE INTO jm_tag VALUES(?,?,?,?,?,?)",
                   [(k, v[0], v[1], v[2], v[3], round(v[4], 3)) for k, v in jm_tag.items()])
    st.executemany("INSERT OR REPLACE INTO jm_cat VALUES(?,?,?,?,?)",
                   [(k, v[0], v[1], v[2], round(v[3], 3)) for k, v in jm_cat.items()])
    st.executemany("INSERT OR REPLACE INTO jm_author VALUES(?,?,?,?,?)",
                   [(k, v[0], v[1], v[2], round(v[3], 3)) for k, v in jm_auth.items()])
    st.execute("INSERT OR REPLACE INTO meta VALUES('built_at',?)",
               (time.strftime("%Y-%m-%d %H:%M:%S"),))
    st.commit()

    # 追加索引
    for sql in ("CREATE INDEX IF NOT EXISTS i1 ON eh_tag(heat)",
                "CREATE INDEX IF NOT EXISTS i2 ON eh_tag(n)",
                "CREATE INDEX IF NOT EXISTS i3 ON eh_tag(ns)",
                "CREATE INDEX IF NOT EXISTS i4 ON jm_tag(heat)",
                "CREATE INDEX IF NOT EXISTS i5 ON jm_tag(n)",
                "CREATE INDEX IF NOT EXISTS i6 ON eh_cat(heat)",
                "CREATE INDEX IF NOT EXISTS i7 ON jm_cat(heat)"):
        st.execute(sql)
    st.commit()

    counts = {
        "eh_tag": st.execute("SELECT COUNT(*) FROM eh_tag").fetchone()[0],
        "eh_cat": st.execute("SELECT COUNT(*) FROM eh_cat").fetchone()[0],
        "jm_tag": st.execute("SELECT COUNT(*) FROM jm_tag").fetchone()[0],
        "jm_cat": st.execute("SELECT COUNT(*) FROM jm_cat").fetchone()[0],
    }
    st.close()
    print(f"完成 {time.time()-t0:.1f}s → {ST}")
    for k, v in counts.items():
        print(f"  {k}: {v:,}")


if __name__ == "__main__":
    main()
