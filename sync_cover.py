import sqlite3
import time

UN = "union.db"


def main():
    u = sqlite3.connect(UN, timeout=120)
    u.execute("PRAGMA busy_timeout=60000")
    t0 = time.time()
    u.execute("CREATE INDEX IF NOT EXISTS idx_w_eh_gid ON work(eh_gid)")
    u.execute("CREATE INDEX IF NOT EXISTS idx_w_jm_id ON work(jm_id)")
    u.commit()
    print(f"索引已建 {time.time()-t0:.1f}s")

    e = sqlite3.connect("eh.db", timeout=60)
    maps = e.execute(
        "SELECT gid, thumb FROM gallery WHERE thumb IS NOT NULL AND thumb!=''").fetchall()
    e.close()
    upd = [(th, g) for g, th in maps]
    for k in range(0, len(upd), 5000):
        u.executemany(
            "UPDATE work SET cover=? WHERE eh_gid=? AND (cover IS NULL OR cover='')",
            upd[k:k + 5000])
        u.commit()
    n = u.execute("SELECT COUNT(*) FROM work WHERE cover IS NOT NULL AND cover!=''").fetchone()[0]
    print(f"同步 {len(upd)} 张 → union.db 有封面 {n:,}（{time.time()-t0:.1f}s）")
    u.close()


if __name__ == "__main__":
    main()
