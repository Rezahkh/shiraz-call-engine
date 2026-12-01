# -*- coding: utf-8 -*-
"""
Shiraz Call Engine v2
Persian Telegram control bot + MTProto audio endpoint in one Python process.
Tested here: Python syntax/compile and packaging only. Live Telegram calls require credentials.
"""
import os
import re
import asyncio
import logging
import sqlite3
import tempfile
from pathlib import Path
from contextlib import closing

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
)
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler, ContextTypes,
    MessageHandler, filters,
)
from pyrogram import Client
from pyrogram.session import StringSession
from pytgcalls import PyTgCalls
from pytgcalls.types import GroupCallConfig
import yt_dlp

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("shiraz-call-engine")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "7188212237"))
API_ID = int(os.getenv("API_ID", "0") or "0")
API_HASH = os.getenv("API_HASH", "").strip()
SESSION_STRING = os.getenv("SESSION_STRING", "").strip()
DB_PATH = os.getenv("DB_PATH", "shiraz_call_engine.sqlite3")
MAX_SEARCH_RESULTS = 6

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN تنظیم نشده است.")
if not API_ID or not API_HASH or not SESSION_STRING:
    raise RuntimeError(
        "برای پخش صدا باید API_ID، API_HASH و SESSION_STRING را در متغیرهای محیطی تنظیم کنید."
    )

db_lock = asyncio.Lock()
audio_client = Client(
    "shiraz_audio",
    api_id=API_ID,
    api_hash=API_HASH,
    session_string=SESSION_STRING,
    no_updates=False,
)
voice = PyTgCalls(audio_client)
active_searches = {}  # user_id -> query result list
selected_group = {}   # user_id -> chat_id


def db():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with closing(db()) as con:
        con.execute("""CREATE TABLE IF NOT EXISTS users(
            user_id INTEGER PRIMARY KEY, role TEXT NOT NULL,
            expires_at INTEGER
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS groups(
            chat_id INTEGER PRIMARY KEY, title TEXT NOT NULL,
            added_by INTEGER NOT NULL
        )""")
        con.commit()
    with closing(db()) as con:
        con.execute(
            "INSERT OR REPLACE INTO users(user_id, role, expires_at) VALUES(?,?,NULL)",
            (OWNER_ID, "owner"),
        )
        con.commit()


def get_role(user_id: int):
    import time
    with closing(db()) as con:
        row = con.execute(
            "SELECT role, expires_at FROM users WHERE user_id=?", (user_id,)
        ).fetchone()
    if not row:
        return None
    if row["expires_at"] and row["expires_at"] < int(time.time()):
        with closing(db()) as con:
            con.execute("DELETE FROM users WHERE user_id=?", (user_id,))
            con.commit()
        return None
    return row["role"]


def is_admin(user_id: int):
    return get_role(user_id) in ("owner", "admin")


def add_user(user_id: int, role: str, hours=None):
    import time
    expires = int(time.time()) + int(hours) * 3600 if hours else None
    with closing(db()) as con:
        con.execute(
            "INSERT OR REPLACE INTO users(user_id, role, expires_at) VALUES(?,?,?)",
            (user_id, role, expires),
        )
        con.commit()


def remove_user(user_id: int):
    if user_id == OWNER_ID:
        return False
    with closing(db()) as con:
        con.execute("DELETE FROM users WHERE user_id=?", (user_id,))
        con.commit()
    return True


def save_group(chat_id: int, title: str, added_by: int):
    with closing(db()) as con:
        con.execute(
            "INSERT OR REPLACE INTO groups(chat_id,title,added_by) VALUES(?,?,?)",
            (chat_id, title, added_by),
        )
        con.commit()


def list_groups():
    with closing(db()) as con:
        return con.execute("SELECT chat_id,title FROM groups ORDER BY title").fetchall()


def get_group(chat_id: int):
    with closing(db()) as con:
        return con.execute("SELECT chat_id,title FROM groups WHERE chat_id=?", (chat_id,)).fetchone()


def keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ ثبت همین گروه", callback_data="register_group")],
        [InlineKeyboardButton("🎙 باز کردن کال", callback_data="open_call"),
         InlineKeyboardButton("⏹ خروج از کال", callback_data="close_call")],
        [InlineKeyboardButton("🔎 جستجوی آهنگ", callback_data="search")],
        [InlineKeyboardButton("⏸ مکث", callback_data="pause"),
         InlineKeyboardButton("▶️ ادامه", callback_data="resume")],
        [InlineKeyboardButton("⏭ آهنگ بعدی", callback_data="skip"),
         InlineKeyboardButton("⏹ توقف آهنگ", callback_data="stop_music")],
        [InlineKeyboardButton("📋 گروه‌های ثبت‌شده", callback_data="groups"),
         InlineKeyboardButton("ℹ️ راهنما", callback_data="help")],
    ])


async def reply(update: Update, text: str, markup=None):
    msg = update.effective_message
    if msg:
        await msg.reply_text(text, reply_markup=markup)


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    role = get_role(uid)
    if not role:
        await reply(update, "⛔ دسترسی شما فعال نیست. از مالک ربات بخواهید دسترسی مهمان ۲۴ ساعته بدهد.")
        return
    await reply(
        update,
        "سلام! 🎧\nبه پنل مدیریت «چت روم شیراز» خوش آمدی.\n\n"
        "برای شروع، ربات را به گروه اضافه کن و دکمه «ثبت همین گروه» را داخل گروه بزن.\n"
        "برای پخش صدا، حساب صوتی جداگانه با SESSION_STRING لازم است؛ این حساب ربات مدیریتی دوم نیست.",
        keyboard(),
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await reply(
        update,
        "راهنمای فارسی:\n"
        "• ثبت گروه: داخل گروه /start را بزن و «ثبت همین گروه» را انتخاب کن.\n"
        "• جستجوی آهنگ: در گفتگوی خصوصی با ربات بنویس «جستجوی آهنگ نام آهنگ».\n"
        "• باز کردن کال: گروه را از فهرست انتخاب کن و «باز کردن کال» را بزن.\n"
        "• کنترل پخش: مکث، ادامه، آهنگ بعدی و توقف آهنگ.\n"
        "• مالک: «ادمین 123456» یا «مهمان 123456» یا «حذف دسترسی 123456».\n\n"
        "نکته: باز/بسته‌کردن کال به حساب صوتی و مجوزهای تلگرام وابسته است. «خروج از کال» حساب صوتی را خارج می‌کند؛ "
        "لزوماً تماس گروه را برای همه پایان نمی‌دهد.",
        keyboard(),
    )


async def show_groups(update: Update, context: ContextTypes.DEFAULT_TYPE, action="choose"):
    groups = list_groups()
    if not groups:
        await reply(update, "هنوز گروهی ثبت نشده. ربات را به گروه اضافه کن و از داخل همان گروه «ثبت همین گروه» را بزن.")
        return
    buttons = []
    for row in groups:
        buttons.append([InlineKeyboardButton(row["title"][:60], callback_data=f"{action}:{row['chat_id']}")])
    await reply(update, "گروه موردنظر را انتخاب کن:", InlineKeyboardMarkup(buttons))


async def search_youtube(query: str):
    def _search():
        opts = {
            "quiet": True, "no_warnings": True, "skip_download": True,
            "extract_flat": True, "default_search": f"ytsearch{MAX_SEARCH_RESULTS}",
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(query, download=False)
            return info.get("entries", []) if info else []
    return await asyncio.to_thread(_search)


async def get_stream_url(url: str):
    def _extract():
        opts = {
            "quiet": True, "no_warnings": True, "format": "bestaudio/best",
            "noplaylist": True, "extract_flat": False,
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
            return info.get("url")
    return await asyncio.to_thread(_extract)


async def play_track(chat_id: int, track: dict):
    webpage = track.get("webpage_url") or track.get("url")
    if not webpage:
        raise RuntimeError("لینک آهنگ پیدا نشد.")
    stream_url = await get_stream_url(webpage)
    if not stream_url:
        raise RuntimeError("آدرس پخش آهنگ دریافت نشد.")
    # auto_start=True asks PyTgCalls to create a group call if none exists.
    await voice.play(chat_id, stream_url, GroupCallConfig(auto_start=True))


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    role = get_role(uid)
    if not role:
        await q.edit_message_text("⛔ دسترسی شما فعال نیست.")
        return
    data = q.data

    if data == "help":
        await q.edit_message_text(
            "راهنما:\nبرای ثبت گروه، دکمه ثبت همین گروه را داخل خود گروه بزن.\n"
            "برای جستجو، در خصوصی بنویس: جستجوی آهنگ نام آهنگ\n"
            "کنترل‌های صوتی فقط برای مالک و ادمین فعال‌اند.",
            reply_markup=keyboard(),
        )
        return

    if data == "register_group":
        chat = q.message.chat
        if chat.type == "private":
            await q.edit_message_text("این دکمه را داخل گروه مقصد بزن، نه در گفتگوی خصوصی.")
            return
        member = await context.bot.get_chat_member(chat.id, uid)
        if member.status not in ("administrator", "creator") and uid != OWNER_ID:
            await q.edit_message_text("برای ثبت گروه باید مدیر گروه باشی.")
            return
        save_group(chat.id, chat.title or str(chat.id), uid)
        await q.edit_message_text(f"✅ گروه «{chat.title}» ثبت شد.")
        return

    if data == "groups":
        await show_groups_from_callback(q)
        return

    if data.startswith("select:"):
        chat_id = int(data.split(":", 1)[1])
        selected_group[uid] = chat_id
        await q.edit_message_text(f"✅ گروه انتخاب شد: {get_group(chat_id)['title']}\nحالا جستجوی آهنگ را بفرست.")
        return

    if data.startswith("track:"):
        if not is_admin(uid):
            await q.edit_message_text("درخواست آهنگ ثبت شد؛ برای پخش باید ادمین تأیید کند.")
            return
        idx = int(data.split(":", 1)[1])
        tracks = active_searches.get(uid, [])
        if idx >= len(tracks):
            await q.edit_message_text("نتایج جستجو منقضی شده‌اند. دوباره جستجو کن.")
            return
        chat_id = selected_group.get(uid)
        if not chat_id:
            await q.edit_message_text("اول یک گروه را از «گروه‌های ثبت‌شده» انتخاب کن.")
            return
        try:
            await q.edit_message_text("⏳ در حال اتصال به کال و پخش آهنگ…")
            await play_track(chat_id, tracks[idx])
            await context.bot.send_message(chat_id, f"🎵 پخش شروع شد: {tracks[idx].get('title','آهنگ')}")
            await context.bot.send_message(uid, "✅ پخش آهنگ در گروه شروع شد.")
        except Exception as e:
            log.exception("play failed")
            await context.bot.send_message(uid, f"❌ پخش انجام نشد: {str(e)[:250]}")
        return

    if data in ("open_call", "close_call", "pause", "resume", "skip", "stop_music"):
        if not is_admin(uid):
            await q.edit_message_text("⛔ این کنترل فقط برای مالک و ادمین است.")
            return
        chat_id = selected_group.get(uid)
        if not chat_id:
            await show_groups_from_callback(q)
            return
        try:
            if data == "open_call":
                # Telegram call is created automatically by PyTgCalls on first play.
                await q.edit_message_text(
                    "برای ساخت کال، ابتدا یک آهنگ را انتخاب کن؛ PyTgCalls کال را هنگام شروع پخش ایجاد می‌کند."
                )
            elif data == "close_call":
                await voice.leave_call(chat_id)
                await q.edit_message_text("✅ حساب صوتی از کال خارج شد. پایان‌دادن کامل تماس برای همه، به مجوز و وضعیت کال وابسته است.")
            elif data == "pause":
                await voice.pause(chat_id)
                await q.edit_message_text("⏸ پخش مکث شد.")
            elif data == "resume":
                await voice.resume(chat_id)
                await q.edit_message_text("▶️ پخش ادامه یافت.")
            elif data in ("skip", "stop_music"):
                await voice.leave_call(chat_id)
                await q.edit_message_text("⏹ پخش متوقف شد و حساب صوتی از کال خارج شد.")
        except Exception as e:
            log.exception("call control failed")
            await q.edit_message_text(f"❌ عملیات انجام نشد: {str(e)[:200]}")
        return

    if data == "search":
        await q.edit_message_text("نام آهنگ را به این شکل بفرست:\nجستجوی آهنگ شادمهر")
        return


async def show_groups_from_callback(q):
    groups = list_groups()
    if not groups:
        await q.edit_message_text("هنوز گروهی ثبت نشده است.")
        return
    buttons = [
        [InlineKeyboardButton(r["title"][:60], callback_data=f"select:{r['chat_id']}")]
        for r in groups
    ]
    await q.edit_message_text("گروه مقصد را انتخاب کن:", reply_markup=InlineKeyboardMarkup(buttons))


async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or not msg.text:
        return
    uid = user.id
    text = msg.text.strip()

    # Persian text commands, since Telegram slash command names must be Latin.
    if text in ("پنل", "منو", "شروع"):
        await start_cmd(update, context)
        return
    if text in ("راهنما", "کمک"):
        await help_cmd(update, context)
        return

    # Register the current group with a Persian text command.
    if text == "ثبت این گروه" and msg.chat.type != "private":
        if not is_admin(uid):
            await reply(update, "⛔ فقط مالک یا ادمین ربات می‌تواند گروه را ثبت کند.")
            return
        save_group(msg.chat.id, msg.chat.title or str(msg.chat.id), uid)
        await reply(update, f"✅ گروه «{msg.chat.title}» ثبت شد.")
        return

    if text.startswith("جستجوی آهنگ "):
        query = text[len("جستجوی آهنگ "):].strip()
        if not query:
            await reply(update, "نام آهنگ را هم بنویس. مثال: جستجوی آهنگ محسن چاوشی")
            return
        if not list_groups():
            await reply(update, "اول ربات را داخل گروه اضافه و گروه را ثبت کن.")
            return
        try:
            await reply(update, "🔎 دارم آهنگ‌ها را جستجو می‌کنم…")
            results = await search_youtube(query)
            results = [r for r in results if r and (r.get("webpage_url") or r.get("url"))][:MAX_SEARCH_RESULTS]
            if not results:
                await reply(update, "نتیجه‌ای پیدا نشد. عبارت دیگری امتحان کن.")
                return
            active_searches[uid] = results
            if uid not in selected_group:
                await show_groups(update, context, "select")
                await reply(update, "بعد از انتخاب گروه، دوباره جستجو کن تا نتایج نمایش داده شود.")
                return
            buttons = []
            for i, track in enumerate(results):
                title = (track.get("title") or f"نتیجه {i+1}")[:55]
                buttons.append([InlineKeyboardButton(f"🎵 {i+1}. {title}", callback_data=f"track:{i}")])
            await reply(update, "یکی از نتیجه‌ها را انتخاب کن:", InlineKeyboardMarkup(buttons))
        except Exception as e:
            log.exception("search failed")
            await reply(update, f"❌ جستجو ناموفق بود: {str(e)[:220]}")
        return

    # Owner-only role management via ordinary Persian messages.
    if uid == OWNER_ID:
        m = re.fullmatch(r"(ادمین|مهمان)\s+(\d{5,15})", text)
        if m:
            target = int(m.group(2))
            if m.group(1) == "ادمین":
                add_user(target, "admin")
                await reply(update, f"✅ کاربر {target} ادمین شد.")
            else:
                add_user(target, "guest", 24)
                await reply(update, f"✅ دسترسی مهمان برای {target} به مدت ۲۴ ساعت فعال شد.")
            return
        m = re.fullmatch(r"حذف دسترسی\s+(\d{5,15})", text)
        if m:
            ok = remove_user(int(m.group(1)))
            await reply(update, "✅ دسترسی حذف شد." if ok else "مالک اصلی قابل حذف نیست.")
            return

    if text in ("گروه‌ها", "گروه های من"):
        if not get_role(uid):
            await reply(update, "⛔ دسترسی شما فعال نیست.")
            return
        await show_groups(update, context, "select")
        return

    if text in ("باز کردن کال", "بستن کال", "مکث موسیقی", "ادامه موسیقی", "توقف موسیقی"):
        if not is_admin(uid):
            await reply(update, "⛔ این فرمان فقط برای مالک و ادمین است.")
            return
        chat_id = selected_group.get(uid)
        if not chat_id:
            await show_groups(update, context, "select")
            return
        try:
            if text == "باز کردن کال":
                await reply(update, "برای بازشدن کال، یک آهنگ انتخاب کن؛ کال هنگام شروع پخش ساخته می‌شود.")
            elif text == "بستن کال":
                await voice.leave_call(chat_id)
                await reply(update, "حساب صوتی از کال خارج شد؛ تماس ممکن است برای اعضا همچنان باز بماند.")
            elif text == "مکث موسیقی":
                await voice.pause(chat_id); await reply(update, "⏸ مکث شد.")
            elif text == "ادامه موسیقی":
                await voice.resume(chat_id); await reply(update, "▶️ ادامه یافت.")
            else:
                await voice.leave_call(chat_id); await reply(update, "⏹ پخش متوقف شد.")
        except Exception as e:
            await reply(update, f"❌ خطا: {str(e)[:220]}")
        return


async def post_init(application: Application):
    init_db()
    await audio_client.start()
    await voice.start()
    log.info("Audio endpoint started; user=%s", (await audio_client.get_me()).id)


async def post_shutdown(application: Application):
    try:
        await voice.stop()
    except Exception:
        log.exception("voice stop failed")
    try:
        await audio_client.stop()
    except Exception:
        log.exception("audio client stop failed")


def main():
    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("panel", start_cmd))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    log.info("Shiraz Call Engine starting")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
