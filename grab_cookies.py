# -*- coding: utf-8 -*-
"""
从本机浏览器提取 e-hentai / exhentai 登录 cookie → cookies.txt

支持 Firefox（明文 sqlite，优先）与 Edge/Chrome/Brave（DPAPI + AES-GCM）。
只读：把 db（含 -wal/-shm）复制到临时目录再读，不碰浏览器数据。

    python grab_cookies.py           # 抓到就写 cookies.txt
    python grab_cookies.py --show     # 只显示字段（值打码）
"""
import argparse
import base64
import ctypes
import glob
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "cookies.txt")
WANT = ["ipb_member_id", "ipb_pass_hash", "igneous", "sk"]


class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def dpapi_decrypt(data: bytes) -> bytes:
    blob_in = DATA_BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data),
                                               ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
        raise OSError("CryptUnprotectData 失败")
    out = ctypes.string_at(blob_out.pbData, blob_out.cbData)
    ctypes.windll.kernel32.LocalFree(blob_out.pbData)
    return out



def copy_shared(src, dst):
    """用 FILE_SHARE_READ|WRITE|DELETE 打开源文件复制，绕过浏览器的独占锁"""
    GENERIC_READ = 0x80000000
    FILE_SHARE_ALL = 0x1 | 0x2 | 0x4
    OPEN_EXISTING = 3
    INVALID = ctypes.c_void_p(-1).value
    k32 = ctypes.windll.kernel32
    h = k32.CreateFileW(src, GENERIC_READ, FILE_SHARE_ALL, None, OPEN_EXISTING, 0, None)
    if h == INVALID or h is None:
        return False
    try:
        buf = ctypes.create_string_buffer(1 << 20)
        read = ctypes.c_uint32(0)
        with open(dst, "wb") as out:
            while True:
                if not k32.ReadFile(h, buf, len(buf), ctypes.byref(read), None):
                    break
                if read.value == 0:
                    break
                out.write(buf.raw[:read.value])
    finally:
        k32.CloseHandle(h)
    return os.path.getsize(dst) > 0


def copy_db(src, dst_base):
    """连同 -wal/-shm 一起复制，否则 WAL 里的数据看不到"""
    for f in glob.glob(dst_base + "*"):
        try:
            os.remove(f)
        except OSError:
            pass
    for suffix in ("", "-wal", "-shm"):
        s2 = src + suffix
        if os.path.exists(s2):
            if not copy_shared(s2, dst_base + suffix):
                subprocess.run(["cmd", "/c", "copy", "/y", s2, dst_base + suffix],
                               capture_output=True)


# ---------------------------------------------------------------- Firefox
def from_firefox():
    base = os.path.join(os.environ.get("APPDATA", ""), "Mozilla", "Firefox", "Profiles")
    if not os.path.isdir(base):
        return {}
    for prof in os.listdir(base):
        db = os.path.join(base, prof, "cookies.sqlite")
        if not os.path.exists(db):
            continue
        tmp = os.path.join(tempfile.gettempdir(), "ff_cookies.sqlite")
        try:
            copy_db(db, tmp)
            con = sqlite3.connect(tmp)
            rows = con.execute(
                "SELECT name, value FROM moz_cookies "
                "WHERE host LIKE '%e-hentai%' OR host LIKE '%exhentai%'").fetchall()
            con.close()
        except Exception:
            continue
        got = {k: v for k, v in rows if k in WANT and v}
        if got:
            return {"source": f"firefox/{prof}", "cookies": got}
    return {}


# ---------------------------------------------------------------- Chromium
def chromium_key(user_data_dir):
    with open(os.path.join(user_data_dir, "Local State"), encoding="utf-8") as f:
        enc = base64.b64decode(json.load(f)["os_crypt"]["encrypted_key"])
    return dpapi_decrypt(enc[5:])


def from_chromium(label, user_data_dir):
    prof = os.path.join(user_data_dir, "Default")
    db = os.path.join(prof, "Network", "Cookies")
    if not os.path.exists(db):
        db = os.path.join(prof, "Cookies")
    if not os.path.exists(db):
        return {}

    try:
        key = chromium_key(user_data_dir)
    except Exception as e:
        print(f"  [{label}] 取密钥失败: {e}")
        return {}

    tmp = os.path.join(tempfile.gettempdir(), f"{label}_cookies.sqlite")
    copy_db(db, tmp)
    try:
        con = sqlite3.connect(tmp)
        rows = con.execute(
            "SELECT name, encrypted_value, value FROM cookies "
            "WHERE host_key LIKE '%e-hentai%' OR host_key LIKE '%exhentai%'").fetchall()
        con.close()
    except sqlite3.Error as e:
        print(f"  [{label}] 读取失败: {e}")
        return {}

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    got, v20 = {}, 0
    for name, enc, plain in rows:
        if name not in WANT:
            continue
        if plain:
            got[name] = plain
            continue
        enc = enc or b""
        try:
            if enc[:3] in (b"v10", b"v11"):
                got[name] = AESGCM(key).decrypt(enc[3:15], enc[15:], None).decode("utf-8", "ignore")
            elif enc[:3] == b"v20":
                v20 += 1
        except Exception:
            continue
    if v20 and not got:
        print(f"  [{label}] cookie 是 v20 app-bound 加密，离线解不开")
    return {"source": label, "cookies": got} if got else {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", action="store_true")
    a = ap.parse_args()

    print("[*] 扫描浏览器 cookie …")
    result = from_firefox()
    if not result:
        for label, d in [
            ("edge", os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft\\Edge\\User Data")),
            ("chrome", os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google\\Chrome\\User Data")),
            ("brave", os.path.join(os.environ.get("LOCALAPPDATA", ""), "BraveSoftware\\Brave-Browser\\User Data")),
        ]:
            if os.path.isdir(d):
                r = from_chromium(label, d)
                if r:
                    result = r
                    break

    cookies = result.get("cookies") or {}
    if not cookies:
        print("\n[!] 没找到 E-H 登录 cookie（可能没登录过，或被 v20 加密挡住）")
        print("    手动方式：登录 e-hentai.org → F12 → Application → Cookies，复制")
        print("    ipb_member_id / ipb_pass_hash / igneous / sk，一行写入 cookies.txt")
        return 2

    print(f"\n[+] 来源 {result['source']}")
    for k in WANT:
        v = cookies.get(k)
        print(f"    {k:<16}{('✓ ' + v[:6] + '…') if v else '✗ 缺失'}")

    line = "; ".join(f"{k}={cookies[k]}" for k in WANT if k in cookies)
    if a.show:
        print("\n(已隐藏实际值)")
    else:
        with open(OUT, "w", encoding="utf-8") as f:
            f.write(line)
        print(f"\n[+] 写入 {OUT}（{len(cookies)} 个字段）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
