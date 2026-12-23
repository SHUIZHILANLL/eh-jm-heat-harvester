# -*- coding: utf-8 -*-
"""
统一统计库构建器 v2：E-H + JM 合并成「作品」层的跨站统计库

产出 union.db：
  work        作品（跨站合并后一条）
  work_site   作品在各自站点的指标
  work_tag    作品标签
  tag         标签聚合
  author      作者聚合
  work_author 作品作者
  cooccur     标签共现 top
  work_fts    FTS5 全文索引（标题/作者/标签）
  dup_candidate 低置信匹配（人工确认队列）
  meta / ingest_log

用法：python union_build.py
"""
import difflib
import json
import math
import os
import re
import sqlite3
import time
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
EH = os.path.join(HERE, "eh.db")
JM = os.path.join(HERE, "jm.db")
OUT = os.path.join(HERE, "union.db")

BRACKET = re.compile(r"\[[^\]]*\]|\([^)]*\)|\{[^}]*\}|（[^）]*）|【[^】]*】")


def norm_title(t):
    if not t:
        return ""
    t = unicodedata.normalize("NFKC", t).lower()
    t = BRACKET.sub(" ", t)
    t = re.sub(r"[^\w\u3040-\u30ff\u4e00-\u9fff]+", "", t)
    return t


def _jm_ts(d):
    """JM 的 pub_date（'YYYY-MM-DD'）转 unix 秒；失败返回 0"""
    if not d:
        return 0
    try:
        return int(time.mktime(time.strptime(str(d)[:10], "%Y-%m-%d")))
    except Exception:
        return 0


def sim(a, b):
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if (len(a) > 12 and a in b) or (len(b) > 12 and b in a):
        shorter, longer = (a, b) if len(a) < len(b) else (b, a)
        if len(shorter) / max(1, len(longer)) > 0.7:
            return 0.95
    return difflib.SequenceMatcher(None, a, b).ratio()


def load_eh():
    c = sqlite3.connect(EH, timeout=60)
    c.row_factory = sqlite3.Row
    rows = c.execute(
        "SELECT gid,token,title,title_jpn,category,favs,rating,filecount,torrents,"
        "posted,heat,tags,thumb FROM gallery").fetchall()
    c.close()
    return rows


def load_jm():
    c = sqlite3.connect(JM, timeout=60)
    c.row_factory = sqlite3.Row
    rows = c.execute(
        "SELECT album_id,name,authors,tags,page_count,views,likes,comments,heat,"
        "pub_date FROM album").fetchall()
    c.close()
    return rows


def main():
    t0 = time.time()
    if os.path.exists(OUT):
        os.remove(OUT)
    st = sqlite3.connect(OUT, timeout=120)
    st.executescript("""
      CREATE TABLE work(
        work_id INTEGER PRIMARY KEY,
        title TEXT, norm_title TEXT, pages INTEGER, lang TEXT,
        posted INTEGER, year INTEGER,
        n_sites INTEGER DEFAULT 1, n_tags INTEGER DEFAULT 0,
        eh_gid INTEGER, jm_id INTEGER,
        cover TEXT, title_eh TEXT, title_jm TEXT,
        favs INTEGER DEFAULT 0, views INTEGER DEFAULT 0,
        likes INTEGER DEFAULT 0, comments INTEGER DEFAULT 0,
        rating REAL DEFAULT 0, bayes REAL DEFAULT 0,
        heat REAL DEFAULT 0, heat_pct REAL DEFAULT 0);
      CREATE TABLE work_site(
        work_id INTEGER, site TEXT, site_id TEXT, title TEXT, url TEXT, cover TEXT,
        pages INTEGER, posted INTEGER, favs INTEGER, views INTEGER, likes INTEGER,
        comments INTEGER, rating REAL, heat REAL, heat_pct REAL,
        PRIMARY KEY(work_id, site));
      CREATE TABLE tag(ns TEXT, tag TEXT, zh TEXT, n_works INTEGER, heat REAL,
        PRIMARY KEY(ns, tag));
      CREATE TABLE work_tag(work_id INTEGER, ns TEXT, tag TEXT, zh TEXT,
        PRIMARY KEY(work_id, ns, tag));
      CREATE TABLE tag_uni(name TEXT PRIMARY KEY, n_works INTEGER,
        n_eh INTEGER, n_jm INTEGER, heat REAL);
      CREATE TABLE author(name TEXT PRIMARY KEY, n_works INTEGER,
        heat REAL, likes INTEGER);
      CREATE TABLE work_author(work_id INTEGER, name TEXT, role TEXT,
        PRIMARY KEY(work_id, name, role));
      CREATE TABLE cooccur(a_ns TEXT, a_tag TEXT, b_ns TEXT, b_tag TEXT, n INTEGER,
        PRIMARY KEY(a_ns, a_tag, b_ns, b_tag));
      CREATE TABLE dup_candidate(eh_gid INTEGER, jm_id INTEGER, sim REAL, reason TEXT);
      CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);
      CREATE TABLE ingest_log(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT,
        source TEXT, rows INTEGER, note TEXT);
      CREATE VIRTUAL TABLE work_fts USING fts5(title, authors, tags,
        content='', tokenize='unicode61');
    """)

    st.executescript("""
      CREATE INDEX IF NOT EXISTS idx_wt_nt ON work_tag(ns, tag);
      CREATE INDEX IF NOT EXISTS idx_wa_name ON work_author(name);
      CREATE INDEX IF NOT EXISTS idx_ws_site ON work_site(site);
      CREATE INDEX IF NOT EXISTS idx_w_heat ON work(heat_pct);
      CREATE INDEX IF NOT EXISTS idx_w_favs ON work(favs);
      CREATE INDEX IF NOT EXISTS idx_w_posted ON work(posted);
    """)

    eh = load_eh()
    jm = load_jm()
    print(f"读入 E-H {len(eh):,} · JM {len(jm):,}")

    # ---- 标签中文：E-H 用 EhTagTranslation 译文（简体），JM 用 OpenCC 繁转简 ----
    _econ = sqlite3.connect(EH, timeout=60)
    zhmap = {(ns_.lower(), tg_.lower()): (z_ or "").strip()
             for ns_, tg_, z_ in _econ.execute("SELECT ns,tag,zh FROM tag_ns") if z_}
    _econ.close()
    try:
        from opencc import OpenCC
        _cc = OpenCC("t2s")
    except Exception:
        _cc = None

    def zh_of(ns_, tag_):
        if ns_ == "jm":
            return _cc.convert(tag_) if _cc else tag_
        return zhmap.get((ns_.lower(), tag_.lower())) or tag_

    eh_by = {int(r["gid"]): r for r in eh}
    jm_by = {int(r["album_id"]): r for r in jm}
    eh_norm = {g: (norm_title(r["title"] or "") or norm_title(r["title_jpn"] or ""))
               for g, r in eh_by.items()}
    eh_norm_j = {g: norm_title(r["title_jpn"] or "") for g, r in eh_by.items()}
    jm_norm = {g: norm_title(r["name"] or "") for g, r in jm_by.items()}

    def bucket(norms):
        b = {}
        for k, n in norms.items():
            if len(n) >= 6:
                b.setdefault(n[:4], []).append(k)
        return b

    # E-H 的 title 与 title_jpn 都拿来分桶（JM 的日文名常常只对得上 title_jpn）
    eh_b, jm_b = bucket(eh_norm), bucket(jm_norm)
    for k, ids in bucket(eh_norm_j).items():
        eh_b.setdefault(k, []).extend(i for i in ids if i not in set(eh_b.get(k, [])))
    pairs, cand = [], []
    for key, eids in eh_b.items():
        jids = jm_b.get(key)
        if not jids:
            continue
        for eg in eids:
            en = eh_norm[eg]
            enj = eh_norm_j[eg]
            ep = eh_by[eg]["filecount"] or 0
            best = (0.0, None)
            for jg in jids:
                jp = jm_by[jg]["page_count"] or 0
                if ep and jp and abs(ep - jp) / max(ep, jp) > 0.15:
                    continue
                s = max(sim(en, jm_norm[jg]), sim(enj, jm_norm[jg]))
                if s > best[0]:
                    best = (s, jg)
            if best[1] is not None:
                if best[0] >= 0.82:
                    pairs.append((eg, best[1], round(best[0], 3)))
                elif best[0] >= 0.60:
                    cand.append((eg, best[1], round(best[0], 3)))
    pairs.sort(key=lambda x: -x[2])
    used_eh, used_jm = {}, {}
    for eg, jg, s in pairs:
        if eg in used_eh or jg in used_jm:
            continue
        used_eh[eg] = jg
        used_jm[jg] = eg
    print(f"标题匹配：候选 {len(pairs):,}，采纳 {len(used_eh):,}，低置信 {len(cand):,}")

    # 追加二级匹配（union_match2.py 产出：标题相似 / 作者同名 + 标签重合）
    n2 = 0
    for path, why in ((os.path.join(HERE, "union_matches.json"), "二级"),):
        if not os.path.exists(path):
            continue
        try:
            extra = json.load(open(path, encoding="utf-8"))
        except Exception:
            continue
        for eg, jg, sc, reason in extra:
            eg, jg = int(eg), int(jg)
            if eg in used_eh or jg in used_jm:
                continue
            used_eh[eg] = jg
            used_jm[jg] = eg
            n2 += 1
    print(f"二级匹配（作者/页数/标签+标题）：新增采纳 {n2:,}，合并合计 {len(used_eh):,}")

    site_rows, work_rows, wt_rows, wa_rows = [], [], [], []
    tag_n, author_n = {}, {}

    def add(work_id, e=None, j=None):
        """一个 work 只产出 1 条 work_rows ✓"""
        if e is not None:
            site_rows.append((work_id, "eh", str(e["gid"]), e["title"] or "",
                              f"https://e-hentai.org/g/{e['gid']}/{e['token']}/",
                              e["thumb"] or "", e["filecount"] or 0, int(e["posted"] or 0),
                              e["favs"] or 0, 0, 0, 0, e["rating"] or 0.0,
                              e["heat"] or 0.0, None))
            for t in (e["tags"] or "").split(" | "):
                if ":" not in t:
                    continue
                ns, tg = t.split(":", 1)
                ns, tg = ns.strip(), tg.strip()
                wt_rows.append((work_id, ns, tg, zh_of(ns, tg)))
                tag_n[(ns, tg)] = tag_n.get((ns, tg), 0) + 1
            for a in re.findall(r"(?:^|\| )artist:([^|]+)", e["tags"] or ""):
                a = a.strip()
                if a:
                    wa_rows.append((work_id, a, "artist"))
                    author_n[a] = author_n.get(a, 0) + 1
        if j is not None:
            site_rows.append((work_id, "jm", str(j["album_id"]), j["name"] or "",
                              f"https://18comic.vip/album/{j['album_id']}/",
                              f"https://cdn-msp.jmapiproxy3.cc/media/albums/{j['album_id']}_3x4.jpg",
                              j["page_count"] or 0, 0, 0, j["views"] or 0,
                              j["likes"] or 0, j["comments"] or 0, 0.0,
                              j["heat"] or 0.0, None))
            for t in (j["tags"] or "").split(" | "):
                if t.strip():
                    wt_rows.append((work_id, "jm", t.strip(), zh_of("jm", t.strip())))
                    tag_n[("jm", t.strip())] = tag_n.get(("jm", t.strip()), 0) + 1
            for a in (j["authors"] or "").split(","):
                a = a.strip()
                if a:
                    wa_rows.append((work_id, a, "author"))
                    author_n[a] = author_n.get(a, 0) + 1

        # 汇总成一条 work 记录
        rec = {
            "work_id": work_id,
            "title": (e["title"] if e is not None else None) or (j["name"] if j is not None else ""),
            "norm_title": (eh_norm[int(e["gid"])] if e is not None else jm_norm[int(j["album_id"])]),
            "pages": (e["filecount"] if e is not None else j["page_count"]) or 0,
            "posted": (int(e["posted"] or 0) if e is not None else 0)
                      or (_jm_ts(j["pub_date"]) if j is not None else 0),
            "eh_gid": int(e["gid"]) if e is not None else None,
            "jm_id": int(j["album_id"]) if j is not None else None,
            "cover": (e["thumb"] if e is not None else "") or (
                f"https://cdn-msp.jmapiproxy3.cc/media/albums/{j['album_id']}_3x4.jpg"
                if j is not None else ""),
            "title_eh": e["title"] if e is not None else None,
            "title_jm": j["name"] if j is not None else None,
            "favs": (e["favs"] or 0) if e is not None else 0,
            "views": (j["views"] or 0) if j is not None else 0,
            "likes": (j["likes"] or 0) if j is not None else 0,
            "comments": (j["comments"] or 0) if j is not None else 0,
            "rating": (e["rating"] or 0.0) if e is not None else 0.0,
            "heat": max((e["heat"] if e is not None else 0) or 0,
                        (j["heat"] if j is not None else 0) or 0),
            "n_sites": (1 if e is not None else 0) + (1 if j is not None else 0),
        }
        work_rows.append(rec)

    wid = 0
    seen_jm = set()
    for e in eh:
        g = int(e["gid"])
        jg = used_eh.get(g)
        if jg is not None and jg not in seen_jm:
            wid += 1
            add(wid, e, jm_by[jg])
            seen_jm.add(jg)
        else:
            wid += 1
            add(wid, e, None)
    for j in jm:
        if int(j["album_id"]) in seen_jm:
            continue
        wid += 1
        add(wid, None, j)

    print(f"works {len(work_rows):,} · work_site {len(site_rows):,} · work_tag {len(wt_rows):,}")

    st.executemany(
        "INSERT INTO work(work_id,title,norm_title,pages,posted,eh_gid,jm_id,cover,"
        "title_eh,title_jm,favs,views,likes,comments,rating,heat,n_sites) "
        "VALUES(:work_id,:title,:norm_title,:pages,:posted,:eh_gid,:jm_id,:cover,"
        ":title_eh,:title_jm,:favs,:views,:likes,:comments,:rating,:heat,:n_sites)",
        work_rows)
    st.executemany("INSERT OR IGNORE INTO work_site VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   site_rows)
    st.executemany("INSERT OR IGNORE INTO work_tag VALUES(?,?,?,?)", wt_rows)
    st.executemany("INSERT OR IGNORE INTO work_author VALUES(?,?,?)", wa_rows)
    st.executemany("INSERT OR REPLACE INTO tag(ns,tag,zh,n_works) VALUES(?,?,?,?)",
                   [(ns, tg, zh_of(ns, tg), n) for (ns, tg), n in tag_n.items()])
    st.executemany("INSERT OR REPLACE INTO author(name,n_works) VALUES(?,?)",
                   [(n, c) for n, c in author_n.items()])
    st.executemany("INSERT INTO dup_candidate VALUES(?,?,?,?)",
                   [(e, j, s, "title-sim") for e, j, s in cand[:5000]])
    # 二级匹配留下的高置信候选（人工确认队列）
    dp = os.path.join(HERE, "union_dup_extra.json")
    if os.path.exists(dp):
        try:
            extra_c = json.load(open(dp, encoding="utf-8"))[:5000]
            st.executemany("INSERT INTO dup_candidate VALUES(?,?,?,?)",
                           [(int(e), int(j), float(sc), str(rs)) for e, j, sc, rs in extra_c])
        except Exception as ex:
            print("  dup_extra 读取失败:", ex)
    st.commit()

    print(f"  [phase] {time.time()-t0:.0f}s 百分位（各站内部）", flush=True)
    # ---------- 百分位（各站内部，同热度并列取相同名次）----------
    for site in ("eh", "jm"):
        rows = st.execute(
            "SELECT work_id, heat FROM work_site WHERE site=? ORDER BY heat", (site,)).fetchall()
        n = len(rows) or 1
        upd, i = [], 0
        while i < n:
            j = i
            while j + 1 < n and rows[j + 1][1] == rows[i][1]:
                j += 1
            pct = round((j + 1) * 100.0 / n, 2)      # 并列取组内最高名次
            for k in range(i, j + 1):
                upd.append((pct, rows[k][0], site))
            i = j + 1
        st.executemany("UPDATE work_site SET heat_pct=? WHERE work_id=? AND site=?", upd)
    st.commit()

    print(f"  [phase] {time.time()-t0:.0f}s 贝叶斯评分", flush=True)
    # ---------- 贝叶斯评分（E-H，votes 用 favs 代理）----------
    # 贝叶斯：用工作层的 favs 当票数代理，向全局均值 7.0 收缩
    upd = []
    for wid_, favs, rating in st.execute("SELECT work_id, favs, rating FROM work"):
        v = min(favs or 0, 500)
        upd.append((round((v * (rating or 0) + 200 * 7.0) / (v + 200.0), 4), wid_))
    st.executemany("UPDATE work SET bayes=? WHERE work_id=?", upd)
    st.commit()
    # ---------- 综合热度：各站百分位的最大值 0.7 + 平均 0.3 ----------
    st.execute("""
      UPDATE work SET heat_pct = (
        SELECT MAX(ws.heat_pct) * 0.7 + AVG(ws.heat_pct) * 0.3 FROM work_site ws
        WHERE ws.work_id = work.work_id)
    """)
    st.execute("UPDATE work SET heat = COALESCE(heat, 0) * (1 + 0.1 * (n_sites - 1))")
    # ---------- 收藏(E-H)/点赞(JM) 综合分位 ----------
    try:
        from add_like_pct import compute as _compute_like_pct
        _compute_like_pct(st)
        print("  like_pct / likes_all 已计算", flush=True)
    except Exception as ex:
        print("  like_pct 计算失败:", ex)
    # 语言：E-H language tag / JM 中文推断
    st.execute("""UPDATE work SET lang = (
        SELECT wt.tag FROM work_tag wt WHERE wt.work_id=work.work_id
          AND wt.ns='language' LIMIT 1)""")
    st.execute("""UPDATE work SET lang='chinese' WHERE lang IS NULL
        AND (SELECT COUNT(*) FROM work_tag wt WHERE wt.work_id=work.work_id
             AND wt.ns='jm' AND wt.tag IN ('中文','漢化','漢化組','禁漫漢化組')) > 0""")
    st.execute("UPDATE work SET year = CAST(strftime('%Y', posted, 'unixepoch') AS INTEGER) "
               "WHERE posted > 0")
    st.execute("""UPDATE tag SET heat = (SELECT SUM(ws.heat) FROM work_tag wt
        JOIN work w ON w.work_id=wt.work_id JOIN work_site ws ON ws.work_id=w.work_id
        WHERE wt.ns=tag.ns AND wt.tag=tag.tag)""")
    st.execute("CREATE INDEX IF NOT EXISTS idx_wt_zh ON work_tag(zh)")
    st.execute("""INSERT INTO tag_uni(name, n_works, n_eh, n_jm)
        SELECT zh, COUNT(DISTINCT work_id),
               COUNT(DISTINCT CASE WHEN ns<>'jm' THEN work_id END),
               COUNT(DISTINCT CASE WHEN ns='jm' THEN work_id END)
        FROM work_tag GROUP BY zh""")
    st.execute("""UPDATE tag_uni SET heat = (SELECT SUM(w.heat) FROM work_tag wt
        JOIN work w ON w.work_id=wt.work_id WHERE wt.zh = tag_uni.name)""")
    st.execute("CREATE INDEX IF NOT EXISTS idx_tu_heat ON tag_uni(heat)")
    st.execute("CREATE INDEX IF NOT EXISTS idx_tu_n ON tag_uni(n_works)")
    st.commit()
    print(f"  tag_uni（简体中文统一标签）: {st.execute('SELECT COUNT(*) FROM tag_uni').fetchone()[0]:,}", flush=True)

    st.execute("""UPDATE author SET heat = (SELECT SUM(w.heat) FROM work_author wa
        JOIN work w ON w.work_id=wa.work_id WHERE wa.name=author.name),
        likes = (SELECT SUM(w.likes) FROM work_author wa
        JOIN work w ON w.work_id=wa.work_id WHERE wa.name=author.name)""")
    st.execute("""UPDATE work SET n_tags = (SELECT COUNT(*) FROM work_tag wt
        WHERE wt.work_id=work.work_id)""")
    st.commit()

    print(f"  [phase] {time.time()-t0:.0f}s FTS5 全文索引", flush=True)
    # ---------- FTS5 全文索引 ----------
    auth_txt = dict(st.execute(
        "SELECT work_id, GROUP_CONCAT(name, ' ') FROM work_author GROUP BY work_id").fetchall())
    tag_txt = dict(st.execute(
        "SELECT work_id, GROUP_CONCAT(tag || ' ' || zh, ' ') FROM work_tag GROUP BY work_id").fetchall())
    fts = []
    for wid_, te, tj in st.execute("SELECT work_id,title_eh,title_jm FROM work"):
        t = " ".join(x for x in (te, tj) if x)
        fts.append((wid_, t, auth_txt.get(wid_, ""), tag_txt.get(wid_, "")))
    st.executemany("INSERT INTO work_fts(rowid,title,authors,tags) VALUES(?,?,?,?)", fts)
    st.commit()

    print(f"  [phase] {time.time()-t0:.0f}s 标签共现", flush=True)
    # ---------- 标签共现（SQL 自连接，只算高频标签，避免 Python 两两配对爆炸）----------
    # 只取出现 >= 30 次的标签，每作品最多取 8 个，避免组合爆炸
    st.execute("DROP TABLE IF EXISTS _top_tag")
    st.execute("""CREATE TEMP TABLE _top_tag AS
        SELECT ns, tag FROM tag WHERE n_works >= 30""")
    st.execute("""INSERT OR REPLACE INTO cooccur(a_ns,a_tag,b_ns,b_tag,n)
        SELECT a.ns, a.tag, b.ns, b.tag, COUNT(*)
        FROM (SELECT wt.work_id, wt.ns, wt.tag FROM work_tag wt
              JOIN _top_tag t ON t.ns=wt.ns AND t.tag=wt.tag) a
        JOIN (SELECT wt.work_id, wt.ns, wt.tag FROM work_tag wt
              JOIN _top_tag t ON t.ns=wt.ns AND t.tag=wt.tag) b
          ON a.work_id = b.work_id
         AND (a.ns < b.ns OR (a.ns = b.ns AND a.tag < b.tag))
        GROUP BY a.ns, a.tag, b.ns, b.tag
        HAVING COUNT(*) >= 5
        ORDER BY COUNT(*) DESC
        LIMIT 30000""")
    st.commit()

    st.execute("INSERT INTO meta VALUES('built_at', ?)", (time.strftime("%Y-%m-%d %H:%M:%S"),))
    st.commit()

    print("合并后站数:", dict(st.execute(
        "SELECT n_sites, COUNT(*) FROM work GROUP BY n_sites").fetchall()))
    st.close()
    print(f"完成 {time.time()-t0:.1f}s → {OUT}")


if __name__ == "__main__":
    main()
