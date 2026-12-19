"""ربات پاک‌سازی کانال شماره‌ها.

کار ربات:
  ۱. پیام‌های کانال را اسکن می‌کند و اسم فروشگاه و شماره را درمی‌آورد
  ۲. با کلمات کلیدی تشخیص می‌دهد کدام مرتبط با موبایل/لپ‌تاپ/تعمیرات نیست
  ۳. لیست انتخاب‌شده‌ها را صفحه‌به‌صفحه نشان می‌دهد تا بررسی و کم/زیاد کنید
  ۴. بعد از تایید، خودش آن پیام‌ها را از کانال حذف می‌کند

اجرا:  python bot.py
"""

from __future__ import annotations

import asyncio
import csv
import html
import io
import logging
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

from telethon import Button, TelegramClient, events, types, utils
from telethon.errors import MessageDeleteForbiddenError, RPCError

import rules
from store import TABS, Store

BASE = Path(__file__).resolve().parent
PAGE_SIZE = 10
STOP_AFTER_EMPTY = 600  # اسکن بعد از این تعداد آیدی خالی پشت سر هم تمام می‌شود

TAB_TITLE = {
    "remove": "🗑 نامرتبط‌ها",
    "dup": "🔁 تکراری‌ها",
    "unsure": "❓ نامشخص‌ها",
    "keep": "✅ مرتبط‌ها",
}
TAB_HINT = {
    "remove": "این‌ها با کلمات کلیدی نامرتبط تشخیص داده شدند و از قبل برای حذف انتخاب شده‌اند.",
    "dup": "شماره‌هایی که قبلاً در کانال آمده‌اند. از قبل برای حذف انتخاب شده‌اند.",
    "unsure": "ربات مطمئن نیست. از قبل انتخاب نشده‌اند؛ هر کدام نامرتبط است را بزنید.",
    "keep": "این‌ها مرتبط تشخیص داده شده‌اند. اگر اشتباهی هست، بزنید تا برای حذف انتخاب شود.",
}

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
log = logging.getLogger("cleaner")


# ============================================================================
# تنظیمات
# ============================================================================
def load_env(path: Path):
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def parse_proxy(url: str):
    """socks5://user:pass@host:port  یا  http://host:port"""
    if not url:
        return None
    u = urlparse(url)
    return {"proxy_type": u.scheme, "addr": u.hostname, "port": u.port,
            "username": u.username, "password": u.password, "rdns": True}


load_env(BASE / ".env")
try:
    API_ID = int(os.environ["API_ID"])
    API_HASH = os.environ["API_HASH"]
    BOT_TOKEN = os.environ["BOT_TOKEN"]
    ADMINS = {int(x) for x in os.environ["ADMIN_ID"].replace(" ", "").split(",") if x}
except (KeyError, ValueError):
    sys.exit("فایل .env کامل نیست. .env.example را کپی کنید به .env و پر کنید.")

store = Store(BASE / "data" / "cleaner.db")
client = TelegramClient(str(BASE / "data" / "bot"), API_ID, API_HASH,
                        proxy=parse_proxy(os.getenv("PROXY", "")),
                        connection_retries=10, auto_reconnect=True)
client.flood_sleep_threshold = 300  # FloodWait های کوتاه را خودش صبر می‌کند

# اکانت شخصی شما (اختیاری): با login.py وصل می‌شود و فقط برای حذف پیام‌ها استفاده می‌شود
USER_SESSION = BASE / "data" / "user"
user_client = None

state: dict[int, str] = {}   # admin_id -> چیزی که منتظرش هستیم
busy = asyncio.Lock()        # اسکن و حذف هم‌زمان اجرا نشوند


def esc(s):
    return html.escape(str(s or ""))


# ============================================================================
# کانال
# ============================================================================
async def get_channel():
    """InputPeerChannel کانال، یا None اگر هنوز تنظیم نشده یا ربات به آن دسترسی ندارد."""
    cid, ahash = store.get("channel_id"), store.get("channel_hash")
    if cid and ahash:
        return types.InputPeerChannel(int(cid), int(ahash))
    target = store.get("channel_target") or os.getenv("CHANNEL", "").strip()
    if not target:
        return None
    try:
        if target.lstrip("-").isdigit():
            raw = int(target)
            raw = int(str(raw)[4:]) if str(raw).startswith("-100") else abs(raw)
            ent = await client.get_input_entity(types.PeerChannel(raw))
        else:
            ent = await client.get_input_entity(target)
    except (ValueError, RPCError) as e:
        log.warning("cannot resolve channel %s: %s", target, e)
        return None
    if isinstance(ent, types.InputPeerChannel):
        remember_channel(ent)
        return ent
    return None


def remember_channel(ent: types.InputPeerChannel):
    store.set("channel_id", ent.channel_id)
    store.set("channel_hash", ent.access_hash)


def is_our_channel(chat_id) -> bool:
    cid = store.get("channel_id")
    return bool(cid) and chat_id == utils.get_peer_id(types.PeerChannel(int(cid)))


# ============================================================================
# صفحه‌ها (متن + دکمه)
# ============================================================================
def menu_view():
    c = store.counts()
    ch = "✅ تنظیم شده" if store.get("channel_id") else "❌ تنظیم نشده (دکمه ⚙️ کانال)"
    text = (
        "<b>🧹 ربات پاک‌سازی شماره‌ها</b>\n\n"
        f"کانال: {ch}\n"
        f"آخرین اسکن تا پیام: <code>{store.get('last_scanned', '—')}</code>\n\n"
        f"✅ مرتبط: <b>{c['keep']}</b>\n"
        f"🗑 نامرتبط: <b>{c['remove']}</b>\n"
        f"🔁 تکراری: <b>{c['dup']}</b>\n"
        f"❓ نامشخص: <b>{c['unsure']}</b>\n"
        f"⏭ کنار گذاشته (Task ✅✅ / Task ❌): {c['done']}\n"
        f"🧹 حذف‌شده تا الان: {c['deleted']}\n"
        f"حذف با: {'👤 اکانت شما' if user_client else '🤖 ربات'}\n\n"
        f"در حال حاضر <b>{c['selected']}</b> پیام برای حذف انتخاب شده.\n"
        "اول هر بخش را بررسی کنید، بعد «حذف انتخاب‌شده‌ها» را بزنید."
    )
    buttons = [
        [Button.inline("🔍 اسکن کانال", b"s")],
        [Button.inline(f"🗑 نامرتبط ({c['remove']})", b"l:remove:0"),
         Button.inline(f"🔁 تکراری ({c['dup']})", b"l:dup:0")],
        [Button.inline(f"❓ نامشخص ({c['unsure']})", b"l:unsure:0"),
         Button.inline(f"✅ مرتبط ({c['keep']})", b"l:keep:0")],
        [Button.inline(f"🧹 حذف انتخاب‌شده‌ها ({c['selected']})", b"c")],
        [Button.inline("🔤 کلمات کلیدی", b"k"), Button.inline("⚙️ کانال", b"ch")],
        [Button.inline("📤 خروجی شماره‌های باقیمانده", b"e")],
    ]
    return text, buttons


def list_view(tab: str, page: int):
    rows, total = store.page(tab, page, PAGE_SIZE)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    if rows == [] and page > 0:  # صفحه آخر خالی شد
        return list_view(tab, pages - 1)
    c = store.counts()
    lines = [f"<b>{TAB_TITLE[tab]}</b>  ({total} مورد) — صفحه {page + 1} از {pages}",
             f"<i>{TAB_HINT[tab]}</i>", "🗑 = حذف می‌شود    ▫️ = می‌ماند", ""]
    buttons = []
    for r in rows:
        mark = "🗑" if r["sel"] else "▫️"
        city = f" — {esc(r['city'])}" if r["city"] else ""
        lines.append(f"{mark} <b>{esc(r['name']) or '(بی‌نام)'}</b>{city}\n"
                     f"      <code>{r['phone']}</code>  <i>{esc(r['reason'])}</i>")
        label = (r["name"] or r["phone"])[:30]
        buttons.append([Button.inline(f"{mark} {label}", f"t:{tab}:{page}:{r['msg_id']}".encode())])
    if not rows:
        lines.append("چیزی در این بخش نیست 👌")
    nav = []
    if page > 0:
        nav.append(Button.inline("◀️ قبلی", f"l:{tab}:{page - 1}".encode()))
    nav.append(Button.inline(f"{page + 1}/{pages}", b"noop"))
    if page < pages - 1:
        nav.append(Button.inline("بعدی ▶️", f"l:{tab}:{page + 1}".encode()))
    buttons.append(nav)
    if rows:
        buttons.append([Button.inline("🗑 همه این صفحه", f"a:{tab}:{page}:1".encode()),
                        Button.inline("▫️ هیچ‌کدام این صفحه", f"a:{tab}:{page}:0".encode())])
        buttons.append([Button.inline("🗑 کل این بخش", f"A:{tab}:{page}:1".encode()),
                        Button.inline("▫️ هیچ‌کدام کل بخش", f"A:{tab}:{page}:0".encode())])
    buttons.append([Button.inline(f"🧹 حذف انتخاب‌شده‌ها ({c['selected']})", b"c")])
    buttons.append([Button.inline("🏠 منو", b"m")])
    return "\n".join(lines), buttons


def confirm_view():
    sel = store.selected()
    if not sel:
        return "هیچ پیامی برای حذف انتخاب نشده.", [[Button.inline("🏠 منو", b"m")]]
    by_tab = {t: 0 for t in TABS}
    for r in sel:
        by_tab[r["verdict"]] = by_tab.get(r["verdict"], 0) + 1
    detail = "\n".join(f"  {TAB_TITLE[t]}: {n}" for t, n in by_tab.items() if n)
    text = (f"⚠️ <b>{len(sel)}</b> پیام از کانال حذف می‌شود:\n{detail}\n\n"
            "قبل از حذف، یک فایل پشتیبان از همین‌ها برایتان فرستاده می‌شود.\n"
            "حذف از کانال برگشت‌پذیر نیست. مطمئنید؟")
    return text, [[Button.inline("✅ بله، حذف کن", b"y"), Button.inline("❌ نه، برگرد", b"m")]]


def keywords_view():
    keep, remove = store.keywords()
    text = (f"<b>🔤 کلمات کلیدی</b>\n\n"
            f"✅ کلمات مرتبط: {len(keep)}\n🗑 کلمات نامرتبط: {len(remove)}\n\n"
            "اسمی که کلمه مرتبط داشته باشد می‌ماند، اسمی که کلمه نامرتبط داشته باشد برای حذف انتخاب "
            "می‌شود، اگر هر دو یا هیچ‌کدام را داشت «نامشخص» می‌شود.\n\n"
            "<b>دستورها:</b>\n"
            "<code>/keep کلمه</code> ← اضافه به مرتبط‌ها\n"
            "<code>/remove کلمه</code> ← اضافه به نامرتبط‌ها\n"
            "<code>/delword کلمه</code> ← حذف کلمه از هر دو لیست\n\n"
            "مثال: <code>/remove پوشاک بچه</code>\n"
            "بعد از هر تغییر، همه پیام‌ها دوباره دسته‌بندی می‌شوند (انتخاب‌های دستی شما می‌ماند).")
    return text, [[Button.inline("📄 لیست کامل کلمات", b"kl")], [Button.inline("🏠 منو", b"m")]]


def channel_view():
    cur = store.get("channel_target") or os.getenv("CHANNEL", "") or "—"
    ok = "✅ ربات به کانال دسترسی دارد" if store.get("channel_id") else "❌ هنوز وصل نشده"
    text = ("<b>⚙️ تنظیم کانال</b>\n\n"
            f"کانال فعلی: <code>{esc(cur)}</code>\n{ok}\n\n"
            "۱. ربات را در کانال <b>ادمین</b> کنید با دسترسی <b>Delete messages</b>.\n"
            "۲. بعد یکی از این‌ها را همین‌جا بفرستید:\n"
            "   • یک پست از کانال را <b>فوروارد</b> کنید (مطمئن‌ترین راه)\n"
            "   • یا یوزرنیم کانال مثل <code>@mychannel</code>\n"
            "   • یا آیدی عددی مثل <code>-1001234567890</code>")
    return text, [[Button.inline("🏠 منو", b"m")]]


def csv_file(rows, name):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["msg_id", "name", "city", "phone", "verdict", "reason"])
    for r in rows:
        w.writerow([r["msg_id"], r["name"], r["city"], r["phone"], r["verdict"], r["reason"]])
    f = io.BytesIO(("\ufeff" + buf.getvalue()).encode("utf-8"))  # BOM: اکسل فارسی را درست نشان دهد
    f.name = name
    return f


# ============================================================================
# دسترسی
# ============================================================================
def admin_only(fn):
    async def wrapper(event):
        if event.sender_id not in ADMINS:
            if isinstance(event, events.CallbackQuery.Event):
                await event.answer("دسترسی ندارید", alert=True)
            elif event.is_private:
                await event.respond(f"دسترسی ندارید. آیدی شما: <code>{event.sender_id}</code>",
                                    parse_mode="html")
            return
        await fn(event)
    return wrapper


async def show(event, view, edit=True):
    text, buttons = view
    if edit and isinstance(event, events.CallbackQuery.Event):
        try:
            await event.edit(text, buttons=buttons, parse_mode="html", link_preview=False)
            return
        except RPCError as e:  # MessageNotModified و ...
            if "not modified" in str(e).lower():
                return
    await event.respond(text, buttons=buttons, parse_mode="html", link_preview=False)


# ============================================================================
# اسکن و حذف
# ============================================================================
async def probe_ahead(ch, cur):
    """بعد از یک فاصله خالی، جلوتر را نمونه‌برداری می‌کند تا ببیند پیامی هست یا نه.
    (اگر پیام‌های زیادی پشت سر هم پاک شده باشند، اسکن نباید آنجا تمام شود.)
    بزرگ‌ترین آیدی پیدا شده را برمی‌گرداند، یا None."""
    for step in (10, 100, 1000):  # تا ~۱۰۰ هزار پیام جلوتر
        ids = [cur + step * k for k in range(1, 101)]
        msgs = await client.get_messages(ch, ids=ids)
        real = [i for i, m in zip(ids, msgs) if m is not None and not isinstance(m, types.MessageEmpty)]
        if real:
            return max(real)
    return None


async def scan(status_msg, full=False):
    ch = await get_channel()
    if not ch:
        await status_msg.edit("❌ کانال تنظیم نشده یا ربات به آن دسترسی ندارد. از ⚙️ کانال تنظیمش کنید.")
        return
    start = 1 if full else int(store.get("last_scanned", 0)) + 1
    must_reach = int(store.get("max_seen", 0))
    cur, empty, found, last_real, batches = start, 0, 0, start - 1, 0
    gone = []
    while True:
        if empty >= STOP_AFTER_EMPTY and cur > must_reach:
            ahead = await probe_ahead(ch, cur)
            if ahead is None:
                break
            must_reach, empty = ahead, 0  # پیام جلوتر هست: تا آنجا ادامه بده
        ids = list(range(cur, cur + 100))
        msgs = await client.get_messages(ch, ids=ids)
        for mid, m in zip(ids, msgs):
            if m is None or isinstance(m, types.MessageEmpty):
                empty += 1
                gone.append(mid)
                continue
            empty, last_real = 0, mid
            if store.add_post(mid, getattr(m, "message", "") or ""):
                found += 1
        cur += 100
        batches += 1
        if batches % 5 == 0:
            store.commit()
            try:
                await status_msg.edit(f"🔍 در حال اسکن… پیام {cur - 1}\n{found} شماره پیدا شد")
            except RPCError:
                pass
    if full and gone:  # پیام‌هایی که دیگر در کانال نیستند
        store.mark_deleted([i for i in gone if i <= last_real])
    store.commit()
    store.set("last_scanned", max(last_real, start - 1))
    store.reclassify()
    c = store.counts()
    await status_msg.edit(
        f"✅ اسکن تمام شد. {found} پیام شماره‌دار خوانده شد.\n"
        f"آخرین پیام کانال که پیدا شد: {max(last_real, start - 1)}\n\n"
        f"✅ مرتبط: {c['keep']}   🗑 نامرتبط: {c['remove']}   🔁 تکراری: {c['dup']}   "
        f"❓ نامشخص: {c['unsure']}",
        buttons=[[Button.inline("🏠 منو و بررسی", b"m")]])


async def pick_deleter():
    """اگر اکانت شما وصل باشد با آن حذف می‌کند (محدودیت ربات‌ها را ندارد)، وگرنه با ربات."""
    if user_client is not None:
        cid = store.get("channel_id")
        if cid:
            peer = types.PeerChannel(int(cid))
            try:
                return user_client, await user_client.get_input_entity(peer), "اکانت شما"
            except ValueError:
                try:
                    await user_client.get_dialogs()  # کانال را در کش اکانت پیدا کن
                    return user_client, await user_client.get_input_entity(peer), "اکانت شما"
                except (ValueError, RPCError) as e:
                    log.warning("user account cannot see the channel: %s", e)
    ch = await get_channel()
    return client, ch, "ربات"


async def delete_selected(event):
    deleter, ch, who = await pick_deleter()
    if not ch:
        await event.respond("❌ کانال وصل نیست.")
        return
    sel = store.selected()
    if not sel:
        await event.respond("چیزی انتخاب نشده.")
        return
    await client.send_file(event.chat_id, csv_file(sel, "backup_deleted.csv"),
                           caption=f"🗂 پشتیبان {len(sel)} پیامی که الان حذف می‌شوند")
    status = await event.respond(f"🧹 در حال حذف {len(sel)} پیام با {who}…")
    # جدیدترها اول: اگر تلگرام به‌خاطر قدیمی بودن اجازه ندهد، از یک جا به بعد همه رد می‌شوند
    ids = sorted((r["msg_id"] for r in sel), reverse=True)
    ok, failed, gave_up, streak = [], [], False, 0
    for i in range(0, len(ids), 100):
        chunk = ids[i:i + 100]
        try:
            await deleter.delete_messages(ch, chunk)
            store.mark_deleted(chunk)
            ok += chunk
        except MessageDeleteForbiddenError:
            # تلگرام یکی از پیام‌های این دسته را اجازه نداد؛ یکی‌یکی امتحان کن
            for mid in chunk:
                try:
                    await deleter.delete_messages(ch, [mid])
                    store.mark_deleted([mid])
                    ok.append(mid)
                    streak = 0
                except MessageDeleteForbiddenError:
                    failed.append(mid)
                    streak += 1
                await asyncio.sleep(0.3)
                if streak >= 20:  # ۲۰ رد پشت سر هم: بقیه (قدیمی‌ترها) هم حذف نمی‌شوند
                    gave_up = True
                    break
        except RPCError as e:
            log.exception("delete failed")
            store.reclassify()
            await status.edit(
                f"❌ حذف متوقف شد بعد از {len(ok)} پیام.\nخطا: <code>{esc(e)}</code>\n\n"
                "مطمئن شوید ربات در کانال ادمین است و دسترسی Delete messages دارد.",
                parse_mode="html", buttons=[[Button.inline("🏠 منو", b"m")]])
            return
        if gave_up:
            break
        try:
            await status.edit(f"🧹 حذف شد: {len(ok)} از {len(ids)}" +
                              (f"   ⚠️ اجازه نداد: {len(failed)}" if failed else ""))
        except RPCError:
            pass
        await asyncio.sleep(1)
    store.reclassify()  # تکراری‌ها دوباره حساب شوند

    text = f"✅ {len(ok)} پیام از کانال حذف شد."
    if failed:
        not_tried = len(ids) - len(ok) - len(failed)
        text += (f"\n\n⚠️ تلگرام اجازه حذف {len(failed)} پیام را به {who} نداد"
                 + (f" و {not_tried} پیام دیگر امتحان نشد" if gave_up and not_tried else "") + ".\n"
                 "این پیام‌ها هنوز انتخاب شده‌اند و دفعه بعد دوباره امتحان می‌شوند.\n\n")
        if deleter is client:
            text += ("معمولاً علتش این است که تلگرام به ربات‌ها اجازه نمی‌دهد پیام‌های قدیمی‌تر از "
                     "۴۸ ساعت را پاک کنند.\n<b>راه حل:</b> یک بار اکانت خودتان (صاحب یا ادمین کانال) را "
                     "روی سرور وصل کنید تا حذف با اکانت شما انجام شود:\n"
                     "<code>sudo .venv/bin/python login.py</code>\n"
                     "<code>sudo systemctl restart numbers-cleaner-bot</code>")
        else:
            text += "مطمئن شوید اکانت شما در کانال ادمین است و دسترسی Delete messages دارد."
        bad = {r["msg_id"]: r for r in sel}
        await client.send_file(event.chat_id, csv_file([bad[m] for m in failed], "not_deleted.csv"),
                               caption="لیست پیام‌هایی که حذف نشدند")
    await status.edit(text, parse_mode="html",
                      buttons=[[Button.inline("📤 خروجی باقیمانده‌ها", b"e")],
                               [Button.inline("🏠 منو", b"m")]])


async def run_exclusive(event, coro_fn):
    if busy.locked():
        msg = "یک کار دیگر (اسکن یا حذف) در حال انجام است، صبر کنید."
        if isinstance(event, events.CallbackQuery.Event):
            await event.answer(msg, alert=True)
        else:
            await event.respond(msg)
        return
    async with busy:
        try:
            await coro_fn()
        except Exception as e:  # noqa: BLE001
            log.exception("task failed")
            await event.respond(f"❌ خطا: <code>{esc(e)}</code>", parse_mode="html")


# ============================================================================
# هندلرها
# ============================================================================
@client.on(events.NewMessage(pattern=r"^/(start|menu)$", func=lambda e: e.is_private))
@admin_only
async def on_start(event):
    state.pop(event.sender_id, None)
    await show(event, menu_view(), edit=False)


@client.on(events.NewMessage(pattern=r"^/(keep|remove|delword)\s+(.+)$", func=lambda e: e.is_private))
@admin_only
async def on_word(event):
    cmd, word = event.pattern_match.group(1), event.pattern_match.group(2).strip()
    kind = {"keep": "keep", "remove": "remove", "delword": "off"}[cmd]
    before = store.counts()
    store.set_word(word, kind)
    store.reclassify()
    after = store.counts()
    msg = {"keep": "به مرتبط‌ها اضافه شد", "remove": "به نامرتبط‌ها اضافه شد",
           "delword": "از لیست‌ها حذف شد"}[cmd]
    await event.respond(
        f"«{esc(word)}» {msg}.\n\n"
        f"✅ مرتبط: {before['keep']} ← {after['keep']}\n"
        f"🗑 نامرتبط: {before['remove']} ← {after['remove']}\n"
        f"❓ نامشخص: {before['unsure']} ← {after['unsure']}",
        parse_mode="html", buttons=[[Button.inline("🏠 منو", b"m")]])


@client.on(events.NewMessage(pattern=r"^/fullscan$", func=lambda e: e.is_private))
@admin_only
async def on_fullscan(event):
    async def job():
        msg = await event.respond("🔍 اسکن کامل از اول کانال…")
        await scan(msg, full=True)
    await run_exclusive(event, job)


@client.on(events.NewMessage(pattern=r"^/reset$", func=lambda e: e.is_private))
@admin_only
async def on_reset(event):
    store.db.execute("UPDATE posts SET manual=NULL")
    store.commit()
    await event.respond("انتخاب‌های دستی پاک شد؛ انتخاب‌ها برگشت به حالت خودکار.",
                        buttons=[[Button.inline("🏠 منو", b"m")]])


@client.on(events.NewMessage(func=lambda e: e.is_private and not (e.raw_text or "").startswith("/")))
@admin_only
async def on_private_text(event):
    fwd = event.message.fwd_from
    if fwd and isinstance(fwd.from_id, types.PeerChannel):
        try:
            ent = await client.get_input_entity(fwd.from_id)
        except (ValueError, RPCError) as e:
            await event.respond(f"❌ نتوانستم کانال را بشناسم: <code>{esc(e)}</code>", parse_mode="html")
            return
        remember_channel(ent)
        store.set("channel_target", f"-100{fwd.from_id.channel_id}")
        state.pop(event.sender_id, None)
        post_id = fwd.channel_post or 0
        if post_id > int(store.get("max_seen", 0)):
            store.set("max_seen", post_id)  # اسکن حداقل تا این پیام ادامه پیدا می‌کند
        await event.respond(
            f"✅ کانال تنظیم شد (این پست شماره {post_id} است).\n"
            "اسکن حتماً تا این پیام جلو می‌رود؛ برای اطمینان آخرین پست کانال را فوروارد کنید.\n"
            "حالا «🔍 اسکن کانال» را بزنید.",
            buttons=[[Button.inline("🔍 اسکن کانال", b"s")], [Button.inline("🏠 منو", b"m")]])
        return
    if state.get(event.sender_id) == "channel":
        store.set("channel_target", event.raw_text.strip())
        store.db.execute("DELETE FROM meta WHERE k IN ('channel_id','channel_hash')")
        store.commit()
        ok = await get_channel()
        if ok:
            state.pop(event.sender_id, None)
            await event.respond("✅ کانال تنظیم شد. حالا «🔍 اسکن کانال» را بزنید.",
                                buttons=[[Button.inline("🏠 منو", b"m")]])
        else:
            await event.respond("❌ ربات به این کانال دسترسی ندارد. ربات را ادمین کنید و دوباره "
                                "بفرستید، یا یک پست از کانال را فوروارد کنید.")
        return
    await show(event, menu_view(), edit=False)


@client.on(events.CallbackQuery())
@admin_only
async def on_button(event):
    data = event.data.decode()
    parts = data.split(":")
    kind = parts[0]

    if kind == "noop":
        await event.answer()
    elif kind == "m":
        state.pop(event.sender_id, None)
        await show(event, menu_view())
    elif kind == "l":
        await show(event, list_view(parts[1], int(parts[2])))
    elif kind == "t":
        store.toggle(int(parts[3]))
        await show(event, list_view(parts[1], int(parts[2])))
    elif kind == "a":  # کل صفحه
        tab, page, val = parts[1], int(parts[2]), int(parts[3])
        rows, _ = store.page(tab, page, PAGE_SIZE)
        store.set_selected([r["msg_id"] for r in rows], val)
        await show(event, list_view(tab, page))
    elif kind == "A":  # کل بخش
        tab, page, val = parts[1], int(parts[2]), int(parts[3])
        ids = [r["msg_id"] for r in store.db.execute(
            "SELECT msg_id FROM posts WHERE deleted=0 AND verdict=?", (tab,))]
        store.set_selected(ids, val)
        await event.answer(f"{len(ids)} مورد {'انتخاب' if val else 'از انتخاب خارج'} شد")
        await show(event, list_view(tab, page))
    elif kind == "c":
        await show(event, confirm_view())
    elif kind == "y":
        await event.edit("⏳ شروع حذف…")
        await run_exclusive(event, lambda: delete_selected(event))
    elif kind == "s":
        async def job():
            await event.edit("🔍 شروع اسکن…")
            msg = await event.get_message()
            await scan(msg)
        await run_exclusive(event, job)
    elif kind == "k":
        await show(event, keywords_view())
    elif kind == "kl":
        keep, remove = store.keywords()
        f = io.BytesIO(("✅ مرتبط:\n" + "\n".join(keep) + "\n\n🗑 نامرتبط:\n" + "\n".join(remove))
                       .encode("utf-8"))
        f.name = "keywords.txt"
        await event.answer()
        await client.send_file(event.chat_id, f, caption="لیست کامل کلمات کلیدی")
    elif kind == "ch":
        state[event.sender_id] = "channel"
        await show(event, channel_view())
    elif kind == "e":
        rows = store.remaining()
        await event.answer()
        if not rows:
            await event.respond("چیزی باقی نمانده.")
            return
        nums = io.BytesIO(("\n".join(dict.fromkeys(r["phone"] for r in rows)) + "\n").encode())
        nums.name = "numbers.txt"
        await client.send_file(event.chat_id, nums)
        await client.send_file(event.chat_id, csv_file(rows, "numbers.csv"),
                               caption=f"📤 {len(rows)} شماره باقیمانده (بدون موارد انتخاب‌شده برای حذف)")
    else:
        await event.answer()


# ---------- پست‌های جدید کانال خودکار ثبت می‌شوند ----------
@client.on(events.NewMessage(func=lambda e: e.is_channel and not e.is_group))
@client.on(events.MessageEdited(func=lambda e: e.is_channel and not e.is_group))
async def on_channel_post(event):
    if not is_our_channel(event.chat_id):
        return
    store.set("max_seen", max(int(store.get("max_seen", 0)), event.id))
    if store.add_post(event.id, event.raw_text or ""):
        store.commit()
        store.reclassify()  # اگر Task ✅✅ / Task ❌ گرفته باشد، از لیست بررسی بیرون می‌رود


@client.on(events.MessageDeleted())
async def on_channel_delete(event):
    if event.chat_id and is_our_channel(event.chat_id):
        store.mark_deleted(event.deleted_ids)


# ============================================================================
async def start_user_client():
    global user_client
    if not Path(str(USER_SESSION) + ".session").exists():
        return
    uc = TelegramClient(str(USER_SESSION), API_ID, API_HASH,
                        proxy=parse_proxy(os.getenv("PROXY", "")),
                        connection_retries=10, auto_reconnect=True)
    uc.flood_sleep_threshold = 300
    await uc.connect()
    if await uc.is_user_authorized():
        user_client = uc
        log.info("user account connected; deletions will use it")
    else:
        log.warning("data/user.session is not logged in; run login.py again")
        await uc.disconnect()


async def main():
    await client.start(bot_token=BOT_TOKEN)
    me = await client.get_me()
    log.info("bot @%s started", me.username)
    await start_user_client()
    for a in ADMINS:
        try:
            await client.send_message(a, "🤖 ربات پاک‌سازی روشن شد. /start")
        except RPCError:
            log.warning("could not message admin %s (send /start to the bot first)", a)
    await client.run_until_disconnected()


if __name__ == "__main__":
    asyncio.run(main())
