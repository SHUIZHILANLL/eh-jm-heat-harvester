import sqlite3

c = sqlite3.connect("union.db")
tot = c.execute("select count(*) from work").fetchone()[0]
cov = c.execute("select count(*) from work where cover is not null and cover!=''").fetchone()[0]
eh_t = c.execute("select count(*) from work where eh_gid is not null").fetchone()[0]
eh_c = c.execute("select count(*) from work where eh_gid is not null and cover is not null and cover!=''").fetchone()[0]
jm_t = c.execute("select count(*) from work where jm_id is not null").fetchone()[0]
jm_c = c.execute("select count(*) from work where jm_id is not null and cover is not null and cover!=''").fetchone()[0]
print(f"全部 {tot:,}  有封面 {cov:,} ({cov*100//tot}%)")
print(f"E-H  {eh_t:,}  有封面 {eh_c:,} ({eh_c*100//max(1,eh_t)}%)")
print(f"JM   {jm_t:,}  有封面 {jm_c:,} ({jm_c*100//max(1,jm_t)}%)")
