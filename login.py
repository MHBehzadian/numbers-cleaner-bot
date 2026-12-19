#!/usr/bin/env python3
"""وصل کردن اکانت خودتان (صاحب یا ادمین کانال) به ربات، فقط برای حذف پیام‌ها.

تلگرام به ربات‌ها اجازه نمی‌دهد پیام‌های قدیمی کانال را پاک کنند، ولی اکانت ادمین می‌تواند.
یک بار اجرا کنید:
    sudo .venv/bin/python login.py
    sudo systemctl restart numbers-cleaner-bot

شماره، کد تایید و (اگر دارید) رمز دو مرحله‌ای را همین‌جا در ترمینال می‌پرسد.
برای قطع اتصال:  sudo .venv/bin/python login.py --logout
"""

import asyncio
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

from telethon import TelegramClient, types

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
SESSION = DATA / "user"


def load_env(path: Path):
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def parse_proxy(url: str):
    if not url:
        return None
    u = urlparse(url)
    return {"proxy_type": u.scheme, "addr": u.hostname, "port": u.port,
            "username": u.username, "password": u.password, "rdns": True}


def fix_owner(path: Path):
    """اگر با sudo اجرا شده، فایل را به صاحب پوشه data بده تا سرویس ربات بتواند بخواندش."""
    if path.exists():
        os.chmod(path, 0o600)
        if os.geteuid() == 0:
            st = DATA.stat()
            os.chown(path, st.st_uid, st.st_gid)


async def main():
    load_env(BASE / ".env")
    try:
        api_id, api_hash = int(os.environ["API_ID"]), os.environ["API_HASH"]
    except (KeyError, ValueError):
        sys.exit("فایل .env کامل نیست (API_ID و API_HASH لازم است).")
    DATA.mkdir(exist_ok=True)
    client = TelegramClient(str(SESSION), api_id, api_hash,
                            proxy=parse_proxy(os.getenv("PROXY", "")))

    if "--logout" in sys.argv:
        await client.connect()
        if await client.is_user_authorized():
            await client.log_out()
        await client.disconnect()
        for f in DATA.glob("user.session*"):
            f.unlink()
        print("اکانت قطع شد. ربات را ری‌استارت کنید: sudo systemctl restart numbers-cleaner-bot")
        return

    print("شماره را با کد کشور وارد کنید، مثل +98912xxxxxxx")
    await client.start()  # شماره، کد و رمز دو مرحله‌ای را در ترمینال می‌پرسد
    me = await client.get_me()
    if me.bot:
        await client.log_out()
        sys.exit("اینجا باید اکانت خودتان را وارد کنید، نه توکن ربات.")
    print(f"\n✅ وصل شد: {me.first_name or ''} ({me.phone})")

    # بررسی دسترسی به کانالی که در ربات تنظیم شده
    cid = None
    try:
        import sqlite3
        db = sqlite3.connect(str(DATA / "cleaner.db"))
        row = db.execute("SELECT v FROM meta WHERE k='channel_id'").fetchone()
        cid = int(row[0]) if row else None
    except Exception:  # noqa: BLE001
        pass
    if cid:
        await client.get_dialogs()
        try:
            ch = await client.get_entity(types.PeerChannel(cid))
            perms = await client.get_permissions(ch, "me")
            if perms.is_creator or (perms.is_admin and perms.delete_messages):
                print(f"✅ این اکانت در کانال «{ch.title}» اجازه حذف پیام دارد.")
            else:
                print(f"⚠️ این اکانت در کانال «{ch.title}» ادمین با دسترسی Delete messages نیست.")
        except (ValueError, Exception) as e:  # noqa: BLE001
            print(f"⚠️ این اکانت کانال را پیدا نکرد ({e}). عضو و ادمین کانال است؟")
    else:
        print("کانال هنوز در ربات تنظیم نشده؛ بعداً از ⚙️ کانال تنظیمش کنید.")

    await client.disconnect()
    for f in DATA.glob("user.session*"):
        fix_owner(f)
    print("\nحالا ربات را ری‌استارت کنید:\n  sudo systemctl restart numbers-cleaner-bot")


if __name__ == "__main__":
    asyncio.run(main())
