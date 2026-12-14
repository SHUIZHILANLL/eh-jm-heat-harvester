import gzip
import os
import shutil

FILES = ["eh_gallery.csv", "jm_album.csv", "eh_tags.csv", "jm_tags.csv"]
OUT = "release"
os.makedirs(OUT, exist_ok=True)

for f in FILES:
    if not os.path.exists(f):
        print("缺", f)
        continue
    dst = os.path.join(OUT, f + ".gz")
    if os.path.exists(dst) and os.path.getmtime(dst) > os.path.getmtime(f):
        print(f"跳过 {dst}（已是最新） {os.path.getsize(dst)/1e6:.1f} MB")
        continue
    with open(f, "rb") as fi, gzip.open(dst, "wb", compresslevel=6) as fo:
        shutil.copyfileobj(fi, fo, 1024 * 1024)
    print(f"{f}  {os.path.getsize(f)/1e6:.1f} MB → {os.path.getsize(dst)/1e6:.1f} MB")
