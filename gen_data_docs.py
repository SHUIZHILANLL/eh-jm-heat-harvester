# -*- coding: utf-8 -*-
"""
生成数据仓库的静态文件：
  data/sample_eh.csv      E-H 样本 300 行（热度榜前 100 + 随机 200）
  data/sample_jm.csv      JM 样本 300 行
  data/dataset_stats.json 数据集统计（行数、标签数、字段说明等）
  docs/DATA.md 的统计块（本脚本只写 json，文档里引用数字）
"""
import csv
import json
import os
import sqlite3
import time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "data")
os.makedirs(OUT, exist_ok=True)

EH_COLS = ["rank", "heat", "gid", "token", "title", "title_jpn", "category", "uploader",
           "posted", "pages", "rating", "torrents", "favs", "tags", "thumb", "url"]
JM_COLS = ["rank", "heat", "album_id", "name", "authors", "tags", "category", "pages",
           "views", "likes", "comments", "pub_date", "cover", "url"]


def dump_sample(src, dst, cols, n=300):
    """从已导出的全量 CSV 里抽样：前 150 + 等距 150"""
    if not os.path.exists(src):
        print("缺", src)
        return 0
    rows = []
    with open(src, encoding="utf-8-sig") as f:
        r = csv.reader(f)
        head = next(r)
        for row in r:
            rows.append(row)
    total = len(rows)
    pick = rows[:150]
    step = max(1, total // 150)
    pick += rows[150::step][:150]
    with open(dst, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(head)
        w.writerows(pick)
    print(f"{os.path.basename(dst)}: {len(pick)} 行 / 源 {total:,}")
    return total


def main():
    eh_total = dump_sample(os.path.join(HERE, "eh_gallery.csv"),
                           os.path.join(OUT, "sample_eh.csv"), EH_COLS)
    jm_total = dump_sample(os.path.join(HERE, "jm_album.csv"),
                           os.path.join(OUT, "sample_jm.csv"), JM_COLS)

    st = sqlite3.connect(os.path.join(HERE, "stats.db"))
    eh_tags = st.execute("SELECT COUNT(*) FROM eh_tag").fetchone()[0]
    jm_tags = st.execute("SELECT COUNT(*) FROM jm_tag").fetchone()[0]
    eh_top = st.execute(
        "SELECT ns,tag,zh,n,favs FROM eh_tag ORDER BY heat DESC LIMIT 10").fetchall()
    jm_top = st.execute(
        "SELECT tag,n,views,likes FROM jm_tag ORDER BY heat DESC LIMIT 10").fetchall()
    st.close()

    e = sqlite3.connect(os.path.join(HERE, "eh.db"))
    j = sqlite3.connect(os.path.join(HERE, "jm.db"))
    eh_g = e.execute("SELECT COUNT(*) FROM gallery").fetchone()[0]
    eh_f = e.execute("SELECT COUNT(*) FROM gallery WHERE favs>0").fetchone()[0]
    jm_a = j.execute("SELECT COUNT(*) FROM album").fetchone()[0]
    jm_d = j.execute("SELECT COUNT(*) FROM album WHERE views>0").fetchone()[0]
    e.close()
    j.close()

    stats = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "ehentai": {"galleries": eh_g, "with_favcount": eh_f,
                    "tags": eh_tags, "export_rows": eh_total},
        "jmcomic": {"albums": jm_a, "with_detail": jm_d,
                    "tags": jm_tags, "export_rows": jm_total},
        "top_eh_tags": [{"ns": a, "tag": b, "zh": c, "galleries": d, "favs": f}
                        for a, b, c, d, f in eh_top],
        "top_jm_tags": [{"tag": a, "albums": b, "views": c, "likes": d}
                        for a, b, c, d in jm_top],
    }
    json.dump(stats, open(os.path.join(OUT, "dataset_stats.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    print(f"dataset_stats.json: E-H {eh_g:,} / JM {jm_a:,} / 标签 {eh_tags}/{jm_tags}")


if __name__ == "__main__":
    main()
