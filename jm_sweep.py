# -*- coding: utf-8 -*-
"""
JM 标签扫描：按标签逐个翻页收集专辑 ID，再批量补详情

为什么不用分类/榜单：
  分类接口每类前 80 条和榜单高度重复（实测零新增），
  真正有深度的是 tag 检索：JM 的 tag 有几百个，每个都能翻多页。

用法：
    python jm_sweep.py                      # 扫现有库里的 tag + 内置热门 tag
    python jm_sweep.py --tags 巨乳,NTR,無修正 --pages 5
    python jm_sweep.py --detail 3000        # 扫完顺手补详情
"""
import argparse
import sqlite3
import sys
import time

from jm_crawler import connect, make_client, upsert_basic

# 内置种子 tag（中文原生，覆盖面广）
SEED = [
    "巨乳", "NTR", "無修正", "中出", "口交", "後宮", "純愛", "調教", "癡女", "女僕",
    "人妻", "老師", "學生", "姊姊", "妹妹", "眼鏡", "和服", "泳裝", "黑肉", "獸耳",
    "觸手", "催眠", "露出", "攝影", "足交", "肛交", "孕婦", "扶他", "百合", "性轉",
    "韓漫", "中文", "全彩", "短篇", "同人", "單本", "連載中", "劇情向", "戀愛", "校園",
    "奇幻", "冒險", "復仇", "霸凌", "偶像", "藝人", "Cosplay", "3D", "AI生成", "動畫",
]



def _single_instance(name):
    """文件锁保证单实例：抢不到锁说明已有同通道进程在跑，直接退出"""
    import os as _os
    _dir = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "logs")
    _os.makedirs(_dir, exist_ok=True)
    _path = _os.path.join(_dir, f"{name}.lock")
    _f = open(_path, "a+")
    try:
        import msvcrt
        msvcrt.locking(_f.fileno(), msvcrt.LK_NBLCK, 1)
    except Exception:
        print(f"[single-instance] {name} 已有实例在跑，本进程退出", flush=True)
        raise SystemExit(0)
    return _f

def collect(cli, con, tags, pages, rps=1.5):
    total_new = 0
    known = {r[0] for r in con.execute("SELECT album_id FROM album")}
    for i, tag in enumerate(tags, 1):
        got_new = 0
        for page in range(1, pages + 1):
            try:
                res = cli.search_tag(tag, page=page, order_by="mr", time="a", category="0")
            except Exception as e:
                print(f"  [{i}/{len(tags)}] {tag} p{page} 失败 {type(e).__name__}")
                break
            if not res:
                break
            for item in res:
                if isinstance(item, (tuple, list)) and len(item) >= 2:
                    aid = item[0]
                    info = item[1] if isinstance(item[1], dict) else {"name": str(item[1])}
                else:
                    continue
                if int(aid) not in known:
                    known.add(int(aid))
                    got_new += 1
                upsert_basic(con, aid, info)
            con.commit()
            time.sleep(1.0 / rps)
        total_new += got_new
        print(f"  [{i}/{len(tags)}] {tag:<12} 本页段新增 {got_new:<5} 累计 {total_new}", flush=True)
    return total_new


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tags", default=None, help="逗号分隔；默认 库内 tag + 种子")
    ap.add_argument("--pages", type=int, default=4)
    ap.add_argument("--max-tags", type=int, default=120)
    ap.add_argument("--detail", type=int, default=0)
    ap.add_argument("--port", type=int, default=7890)
    a = ap.parse_args()

    _LOCK = _single_instance("jm_sweep")
    con = connect("jm.db")
    if a.tags:
        tags = [t.strip() for t in a.tags.split(",") if t.strip()]
    else:
        db_tags = [r[0] for r in con.execute(
            "SELECT tag, COUNT(*) n FROM jm_tag GROUP BY tag ORDER BY n DESC LIMIT ?",
            (a.max_tags,))]
        seen, tags = set(), []
        for t in SEED + db_tags:
            if t not in seen:
                seen.add(t)
                tags.append(t)
        tags = tags[:a.max_tags]

    print(f"[sweep] {len(tags)} 个 tag × {a.pages} 页")
    cli = make_client(a.port)
    n = collect(cli, con, tags, a.pages)
    total = con.execute("SELECT COUNT(*) FROM album").fetchone()[0]
    print(f"\n[sweep] 新增 {n}，库内专辑 {total}")

    if a.detail:
        print(f"[detail] 开始补 {a.detail} 条详情 …")
        import subprocess
        os_args = [sys.executable, "-u", "jm_crawler.py", "--detail", str(a.detail),
                   "--workers", "6", "--rps", "2", "--top", "3"]
        subprocess.run(os_args)


if __name__ == "__main__":
    main()
