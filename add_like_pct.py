# -*- coding: utf-8 -*-
"""给 union.db 的 work 表加两列：
   likes_all  = favs + likes（原始总数，仅展示用）
   like_pct   = 收藏/点赞 的跨站综合分位（站内百分位 → 0.7*max + 0.3*avg）
用法：python add_like_pct.py
"""
import sqlite3
import time

DB = "union.db"
p = "union_build.py"


def compute(c):
    cols = [r[1] for r in c.execute("PRAGMA table_info(work)")]
    if "like_pct" not in cols:
        c.execute("ALTER TABLE work ADD COLUMN like_pct REAL")
    if "likes_all" not in cols:
        c.execute("ALTER TABLE work ADD COLUMN likes_all INTEGER")
    c.execute("UPDATE work SET likes_all = COALESCE(favs,0) + COALESCE(likes,0)")

    def pct_map(where, col):
        rows = c.execute(f"SELECT work_id, {col} FROM work WHERE {where} ORDER BY {col}").fetchall()
        n = len(rows) or 1
        out, i = {}, 0
        while i < n:
            j = i
            while j + 1 < n and rows[j + 1][1] == rows[i][1]:
                j += 1
            p = round((j + 1) * 100.0 / n, 3)
            for k in range(i, j + 1):
                out[rows[k][0]] = p
            i = j + 1
        return out

    eh = pct_map("eh_gid IS NOT NULL", "favs")
    jm = pct_map("jm_id IS NOT NULL", "likes")
    upd = []
    for wid, eg, jg in c.execute("SELECT work_id, eh_gid, jm_id FROM work"):
        pe = eh.get(wid) if eg is not None else None
        pj = jm.get(wid) if jg is not None else None
        if pe is not None and pj is not None:
            lp = 0.7 * max(pe, pj) + 0.3 * (pe + pj) / 2.0
        elif pe is not None:
            lp = pe
        elif pj is not None:
            lp = pj
        else:
            lp = 0.0
        upd.append((round(lp, 3), wid))
    c.executemany("UPDATE work SET like_pct=? WHERE work_id=?", upd)
    c.execute("CREATE INDEX IF NOT EXISTS idx_w_like_pct ON work(like_pct)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_w_likes_all ON work(likes_all)")
    c.commit()


if __name__ == "__main__":
    t0 = time.time()
    c = sqlite3.connect(DB, timeout=60)
    c.execute("PRAGMA busy_timeout=60000")
    compute(c)
    n = c.execute("SELECT COUNT(*) FROM work WHERE like_pct>0").fetchone()[0]
    print(f"like_pct 计算完成: {n:,} 条有值 ({time.time()-t0:.1f}s)")
    for r in c.execute("SELECT title, favs, likes, likes_all, like_pct, n_sites FROM work ORDER BY like_pct DESC LIMIT 5"):
        print("  ", r[4], "|", r[0][:44], "| favs", r[1], "likes", r[2], "n_sites", r[5])
    c.close()
