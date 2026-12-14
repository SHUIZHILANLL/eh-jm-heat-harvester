# -*- coding: utf-8 -*-
"""
二级匹配：作者 + 页数 + 标签重合（E-H 标签用中文译文转繁后与 JM 标签比）

思路：
  1. E-H 标签有中文译文（EhTagTranslation，45k 条，简体）→ OpenCC 转繁体 → 与 JM 标签对齐
  2. 只保留 JM 侧文档频率 (df) 在 [2, 2500] 的"中等稀有"标签（太常见没区分度）
  3. 每个 E-H 作品取 3 个最稀有的可对齐标签 → 用倒排表取交集找候选 JM 作品
  4. 打分：标签重合数 + 页数接近 + 作者同名
  5. 决策：
       重合 >= 3 且页数差 <= 10%      → 接受（强）
       重合 >= 2 且页数差 <= 15%      → 进候选（人工确认队列）
       作者同名（规范化后）且页数差<=5% → 直接接受（中）

输出：
    union_matches.json   接受的 (eh_gid, jm_id, score, reason)
    union_dup_extra.json 人工确认候选

用法：python union_match2.py
"""
import json
import os
import re
import sqlite3
import time
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
EH = os.path.join(HERE, "eh.db")
JM = os.path.join(HERE, "jm.db")
OUT_M = os.path.join(HERE, "union_matches.json")
OUT_D = os.path.join(HERE, "union_dup_extra.json")

try:
    from opencc import OpenCC
    _cc = OpenCC("s2t")
except Exception:
    _cc = None

BAD = re.compile(r"\s+")


def clean(t):
    return (t or "").replace("\t", " ").replace("\n", " ").strip()


def s2t(t):
    if not t:
        return ""
    return _cc.convert(t) if _cc else t


def norm_author(a):
    a = unicodedata.normalize("NFKC", a or "").lower()
    return BAD.sub("", a).strip("[]()（）【】")


def main():
    t0 = time.time()
    # ---- E-H: 作品页数 + 标签(取 zh) + 作者 ----
    eh = sqlite3.connect(EH, timeout=120)
    zh = {(ns.lower(), tg.lower()): (z or "") for ns, tg, z in
          eh.execute("SELECT ns,tag,zh FROM tag_ns")}

    eh_pages = {int(g): (p or 0) for g, p in
                eh.execute("SELECT gid,filecount FROM gallery")}
    eh_artists = {}
    for g, t in eh.execute("SELECT gid,tags FROM gallery"):
        a = re.findall(r"(?:^|\| )artist:([^|]+)", t or "")
        if a:
            eh_artists[int(g)] = {norm_author(x) for x in a if x.strip()}

    # E-H (gid -> 可对齐的繁体标签集合)
    eh_tags = {}
    for g, ns, tg in eh.execute("SELECT gid,ns,tag FROM gallery_tag"):
        z = zh.get((ns.lower(), tg.lower()), "")
        if z:
            eh_tags.setdefault(int(g), set()).add(s2t(clean(z)))
    eh.close()

    # ---- 标题归一化（弱信号） ----
    import difflib

    def _norm(t):
        t = unicodedata.normalize("NFKC", t or "").lower()
        t = re.sub(r"\[[^\]]*\]|\([^)]*\)|\{[^}]*\}|（[^）]*）|【[^】]*】", " ", t)
        return re.sub(r"[^\w\u3040-\u30ff\u4e00-\u9fff]+", "", t)

    eh_title = {}
    e2 = sqlite3.connect(EH, timeout=120)
    for g, t in e2.execute("SELECT gid, title FROM gallery"):
        eh_title[int(g)] = _norm(t)
    e2.close()

    jm_title = {}
    j2 = sqlite3.connect(JM, timeout=120)
    for aid, n in j2.execute("SELECT album_id, name FROM album"):
        jm_title[int(aid)] = _norm(n)
    j2.close()

    def tsim(a, b):
        if not a or not b:
            return 0.0
        if a == b:
            return 1.0
        return difflib.SequenceMatcher(None, a, b).quick_ratio() * 0.99

    # ---- JM: 页数 + 标签 + 作者 ----
    jm = sqlite3.connect(JM, timeout=120)
    jm_pages, jm_tags, jm_auth = {}, {}, {}
    for aid, name, authors, tags, pc in jm.execute(
            "SELECT album_id,name,authors,tags,page_count FROM album"):
        aid = int(aid)
        jm_pages[aid] = pc or 0
        jm_tags[aid] = {clean(x) for x in (tags or "").split(" | ") if clean(x)}
        jm_auth[aid] = {norm_author(x) for x in (authors or "").split(",") if x.strip()}
    jm.close()

    # ---- JM 标签倒排（df 限 [2,2500]） ----
    df = {}
    for aid, ts in jm_tags.items():
        for t in ts:
            df[t] = df.get(t, 0) + 1
    post = {}
    for aid, ts in jm_tags.items():
        for t in ts:
            if 2 <= df.get(t, 0) <= 2500:
                post.setdefault(t, []).append(aid)
    print(f"JM 标签 df 分布: 可对齐标签池 {len(post):,} 个（2≤df≤2500）")

    # ---- 作者倒排（同名作者） ----
    auth_post = {}
    for aid, s in jm_auth.items():
        for a in s:
            if len(a) >= 4:
                auth_post.setdefault(a, []).append(aid)

    pairs = []
    cands = []
    used = set()
    checked = 0
    for g, ts in eh_tags.items():
        good = [t for t in ts if t in post]
        if not good:
            continue
        good.sort(key=lambda t: df.get(t, 0))     # 稀有优先
        good = good[:5]
        # 取倒排交集（用最短的列表作基准）
        good.sort(key=lambda t: len(post[t]))
        base = post[good[0]]
        others = [set(post[t]) for t in good[1:]]
        for jg in base:
            checked += 1
            if jg in used:
                continue
            ov = 1 + sum(1 for s in others if jg in s)
            pg = jm_pages.get(jg, 0)
            ep = eh_pages.get(g, 0)
            pclose = 1.0 - abs(ep - pg) / max(ep, pg, 1) if (ep and pg) else 0.0
            amatch = bool(eh_artists.get(g, set()) & jm_auth.get(jg, set()))
            ts = tsim(eh_title.get(g, ""), jm_title.get(jg, "")) if ov >= 2 else 0.0
            # 数字冲突：两边标题里都有数字但完全不重合（卷第不同）→ 直接否
            ne = set(re.findall(r"\d+", eh_title.get(g, "")))
            nj = set(re.findall(r"\d+", jm_title.get(jg, "")))
            conflict = bool(ne and nj and not (ne & nj))
            score = round(ov + pclose + (1.5 if amatch else 0) + ts * 2
                          - (2.0 if conflict else 0), 3)
            reason = f"tag{ov}+page{int(pclose*100)}" + ("+author" if amatch else "") \
                     + (f"+title{int(ts*100)}" if ts >= 0.5 else "") \
                     + ("+numconflict" if conflict else "")
            ok = False
            if not conflict:
                if ts >= 0.55:
                    ok = True
                elif amatch and pclose >= 0.90 and ov >= 2:
                    ok = True
                elif ov >= 5 and ts >= 0.3:
                    ok = True
            if ok:
                pairs.append([g, jg, score, reason])
                used.add(jg)
            elif ov >= 2 or conflict:
                cands.append([g, jg, score, reason])

    # 去重（同一 eh / 同一 jm 只留一个，按分数从高到低贪心）
    seen_e, seen_j = set(), set()
    final = []
    for p in sorted(pairs, key=lambda x: -x[2]):
        if p[0] in seen_e or p[1] in seen_j:
            continue
        seen_e.add(p[0])
        seen_j.add(p[1])
        final.append(p)
    print(f"二级匹配：扫描 {checked:,} 对 → 接受 {len(final):,}，候选 {len(cands):,}"
          f"（{time.time()-t0:.1f}s）")

    json.dump(final, open(OUT_M, "w", encoding="utf-8"), ensure_ascii=False)
    json.dump(cands[:20000], open(OUT_D, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"→ {os.path.basename(OUT_M)} ({len(final)}) / {os.path.basename(OUT_D)} ({min(len(cands),20000)})")


if __name__ == "__main__":
    main()
