import sqlite3

e = sqlite3.connect("eh.db")
n = e.execute("select count(*) from gallery where thumb is not null and thumb!=''").fetchone()[0]
print(f"eh.db thumb: {n:,}")
u = sqlite3.connect("union.db")
m = u.execute("select count(*) from work where cover is not null and cover!=''").fetchone()[0]
print(f"union cover: {m:,}")
