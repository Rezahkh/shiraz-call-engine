#!/usr/bin/env python3
# Shiraz Call Engine - Telegram management bot starter
# Audio/voice-call engine is NOT included in this first version.
# Python 3.10+ | python-telegram-bot 21.10

import os
import sqlite3
import logging
from datetime import datetime, timedelta, timezone
from functools import wraps
from html import escape

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand
from telegram.constants import ChatType, ParseMode
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    ContextTypes,
)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID_RAW = os.getenv("OWNER_ID", "").strip()
DATABASE_PATH = os.getenv("DATABASE_PATH", "bot_data.sqlite3").strip()
GUEST_HOURS = 24

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is missing. Set it in Railway Variables.")
if not OWNER_ID_RAW.isdigit():
    raise RuntimeError("OWNER_ID must be your numeric Telegram user ID.")
OWNER_ID = int(OWNER_ID_RAW)

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("shiraz-call-engine")

def now_utc():
    return datetime.now(timezone.utc)

def db():
    conn = sqlite3.connect(DATABASE_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                role TEXT NOT NULL,
                expires_at TEXT,
                added_by INTEGER,
                created_at TEXT NOT NULL
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                event TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        con.execute(
            "INSERT OR IGNORE INTO users(user_id, role, expires_at, added_by, created_at) "
            "VALUES(?, 'owner', NULL, ?, ?)",
            (OWNER_ID, OWNER_ID, now_utc().isoformat()),
        )
        con.execute(
            "INSERT OR IGNORE INTO settings(key, value) VALUES('locked', '0')"
        )

def log_event(user_id, event):
    with db() as con:
        con.execute(
            "INSERT INTO events(user_id, event, created_at) VALUES(?, ?, ?)",
            (user_id, event, now_utc().isoformat()),
        )

def get_user(user_id):
    with db() as con:
        row = con.execute(
            "SELECT * FROM users WHERE user_id=?", (user_id,)
        ).fetchone()
    if not row:
        return None
    if row["role"] == "guest" and row["expires_at"]:
        try:
            expiry = datetime.fromisoformat(row["expires_at"])
            if expiry <= now_utc():
                with db() as con:
                    con.execute("DELETE FROM users WHERE user_id=?", (user_id,))
                log_event(user_id, "guest_expired")
                return None
        except ValueError:
            return None
    return row

def role_of(user_id):
    if user_id == OWNER_ID:
        return "owner"
    row = get_user(user_id)
    return row["role"] if row else None

def is_locked():
    with db() as con:
        row = con.execute(
            "SELECT value FROM settings WHERE key='locked'"
        ).fetchone()
    return bool(row and row["value"] == "1")

def set_locked(value):
    with db() as con:
        con.execute(
            "INSERT INTO settings(key, value) VALUES('locked', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            ("1" if value else "0",),
        )

def private_only(func):
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not update.effective_chat or update.effective_chat.type != ChatType.PRIVATE:
            if update.effective_message:
                await update.effective_message.reply_text(
                    "برای امنیت، دستورات مدیریتی فقط در گفت‌وگوی خصوصی با ربات فعال‌اند."
                )
            return
        return await func(update, context)
    return wrapper

async def deny(update, text="اجازه دسترسی به این بخش را نداری."):
    if update.callback_query:
        await update.callback_query.answer(text, show_alert=True)
    elif update.effective_message:
        await update.effective_message.reply_text(text)

def panel_keyboard(role):
    rows = [
        [InlineKeyboardButton("📊 وضعیت ربات", callback_data="status")],
    ]
    if role in ("owner", "admin"):
        rows += [
            [InlineKeyboardButton("👥 راهنمای مدیریت کاربران", callback_data="user_help")],
            [InlineKeyboardButton("🔐 وضعیت قفل امنیتی", callback_data="lock_status")],
        ]
    rows += [
        [InlineKeyboardButton("🎵 موتور صوتی", callback_data="audio_status")],
        [InlineKeyboardButton("ℹ️ راهنما", callback_data="help")],
    ]
    return InlineKeyboardMarkup(rows)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user:
        return
    role = role_of(user.id)
    log_event(user.id, "start")
    if role is None:
        await update.effective_message.reply_text(
            f"سلام {user.first_name}!\n"
            "این ربات خصوصی است و هنوز دسترسی شما فعال نشده.\n"
            f"شناسه تلگرام شما: `{user.id}`\n"
            "این شناسه را برای مالک ربات بفرستید تا در صورت تأیید، دسترسی بدهد.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return
    if is_locked() and role != "owner":
        await update.effective_message.reply_text(
            "ربات موقتاً در حالت قفل امنیتی است. بعداً دوباره تلاش کنید."
        )
        return
    await update.effective_message.reply_text(
        f"سلام {escape(user.first_name)} 🌟\n"
        f"به Shiraz Call Engine خوش آمدی.\n"
        f"سطح دسترسی: <b>{role_label(role)}</b>\n\n"
        "از دکمه زیر برای باز کردن پنل استفاده کن.",
        parse_mode=ParseMode.HTML,
        reply_markup=panel_keyboard(role),
    )

def role_label(role):
    return {"owner": "مالک", "admin": "مدیر ربات", "guest": "مهمان"} .get(role, "بدون دسترسی")

async def panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    role = role_of(user.id) if user else None
    if not role:
        return await deny(update)
    if is_locked() and role != "owner":
        return await deny(update, "ربات در حالت قفل امنیتی است.")
    await update.effective_message.reply_text(
        f"پنل Shiraz Call Engine\nسطح دسترسی: {role_label(role)}",
        reply_markup=panel_keyboard(role),
    )

async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    user = update.effective_user
    role = role_of(user.id) if user else None
    if not role:
        return await deny(update)
    if is_locked() and role != "owner":
        return await deny(update, "ربات در حالت قفل امنیتی است.")
    await q.answer()
    if q.data == "status":
        text = (
            "📊 <b>وضعیت ربات</b>\n"
            "ربات مدیریتی: فعال\n"
            f"قفل امنیتی: {'روشن' if is_locked() else 'خاموش'}\n"
            "موتور تماس صوتی: هنوز متصل نشده"
        )
    elif q.data == "user_help" and role in ("owner", "admin"):
        text = (
            "👥 <b>مدیریت دسترسی‌ها</b>\n"
            "<code>/guest USER_ID</code> — مهمان ۲۴ ساعته\n"
            "<code>/revoke USER_ID</code> — لغو دسترسی\n"
            "<code>/users</code> — فهرست کاربران\n"
            "فقط مالک می‌تواند مدیر جدید اضافه کند."
        )
    elif q.data == "lock_status" and role in ("owner", "admin"):
        text = f"قفل امنیتی: {'روشن' if is_locked() else 'خاموش'}"
    elif q.data == "audio_status":
        text = (
            "🎵 <b>موتور صوتی</b>\n"
            "این نسخه فقط پنل مدیریتی است.\n"
            "پخش موزیک، اتصال به کال و حذف نویز هنوز پیاده‌سازی نشده‌اند؛ "
            "برای آن‌ها باید موتور MTProto/صوتی جداگانه ساخته و روی محیط سازگار آزمایش شود."
        )
    elif q.data == "help":
        text = (
            "ℹ️ <b>راهنما</b>\n"
            "/start — شروع\n/panel — پنل\n/id — شناسه تلگرام\n"
            "دستورات مدیریتی فقط در گفت‌وگوی خصوصی کار می‌کنند."
        )
    else:
        text = "این گزینه برای سطح دسترسی شما فعال نیست."
    await q.edit_message_text(text, parse_mode=ParseMode.HTML,
                              reply_markup=panel_keyboard(role))

async def my_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    if u:
        await update.effective_message.reply_text(f"Telegram ID: {u.id}")

async def guest(update: Update, context: ContextTypes.DEFAULT_TYPE):
    actor = update.effective_user
    actor_role = role_of(actor.id) if actor else None
    if actor_role not in ("owner", "admin"):
        return await deny(update)
    if len(context.args) != 1 or not context.args[0].isdigit():
        return await update.effective_message.reply_text(
            "روش استفاده:\n/guest USER_ID"
        )
    target = int(context.args[0])
    if target == OWNER_ID:
        return await update.effective_message.reply_text("مالک قابل تغییر نیست.")
    expiry = (now_utc() + timedelta(hours=GUEST_HOURS)).isoformat()
    with db() as con:
        con.execute(
            "INSERT INTO users(user_id, role, expires_at, added_by, created_at) "
            "VALUES(?, 'guest', ?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET role='guest', expires_at=excluded.expires_at, added_by=excluded.added_by",
            (target, expiry, actor.id, now_utc().isoformat()),
        )
    log_event(actor.id, f"grant_guest:{target}")
    await update.effective_message.reply_text(
        f"دسترسی مهمان برای شناسه {target} به مدت ۲۴ ساعت فعال شد."
    )

async def add_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    actor = update.effective_user
    if not actor or actor.id != OWNER_ID:
        return await deny(update, "فقط مالک می‌تواند مدیر اضافه کند.")
    if len(context.args) != 1 or not context.args[0].isdigit():
        return await update.effective_message.reply_text("روش استفاده:\n/admin USER_ID")
    target = int(context.args[0])
    if target == OWNER_ID:
        return await update.effective_message.reply_text("این شناسه از قبل مالک است.")
    with db() as con:
        con.execute(
            "INSERT INTO users(user_id, role, expires_at, added_by, created_at) "
            "VALUES(?, 'admin', NULL, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET role='admin', expires_at=NULL, added_by=excluded.added_by",
            (target, OWNER_ID, now_utc().isoformat()),
        )
    log_event(OWNER_ID, f"grant_admin:{target}")
    await update.effective_message.reply_text(f"شناسه {target} مدیر ربات شد.")

async def revoke(update: Update, context: ContextTypes.DEFAULT_TYPE):
    actor = update.effective_user
    actor_role = role_of(actor.id) if actor else None
    if actor_role not in ("owner", "admin"):
        return await deny(update)
    if len(context.args) != 1 or not context.args[0].isdigit():
        return await update.effective_message.reply_text("روش استفاده:\n/revoke USER_ID")
    target = int(context.args[0])
    if target == OWNER_ID:
        return await update.effective_message.reply_text("دسترسی مالک قابل لغو نیست.")
    row = get_user(target)
    if row and row["role"] == "admin" and actor_role != "owner":
        return await update.effective_message.reply_text("مدیر فقط توسط مالک قابل حذف است.")
    with db() as con:
        con.execute("DELETE FROM users WHERE user_id=?", (target,))
    log_event(actor.id, f"revoke:{target}")
    await update.effective_message.reply_text(f"دسترسی شناسه {target} لغو شد.")

async def users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    actor = update.effective_user
    if not actor or role_of(actor.id) not in ("owner", "admin"):
        return await deny(update)
    with db() as con:
        rows = con.execute(
            "SELECT user_id, role, expires_at FROM users ORDER BY role, user_id LIMIT 100"
        ).fetchall()
    lines = ["👥 <b>کاربران ثبت‌شده</b>"]
    for r in rows:
        expiry = ""
        if r["role"] == "guest" and r["expires_at"]:
            expiry = " — پایان: " + escape(r["expires_at"][:16].replace("T", " "))
        lines.append(f"<code>{r['user_id']}</code> — {role_label(r['role'])}{expiry}")
    await update.effective_message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)

async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    actor = update.effective_user
    if not actor or role_of(actor.id) not in ("owner", "admin"):
        return await deny(update)
    with db() as con:
        total = con.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
        admins = con.execute("SELECT COUNT(*) n FROM users WHERE role='admin'").fetchone()["n"]
        guests = con.execute("SELECT COUNT(*) n FROM users WHERE role='guest'").fetchone()["n"]
        events = con.execute("SELECT COUNT(*) n FROM events").fetchone()["n"]
    await update.effective_message.reply_text(
        f"📊 آمار\nکل دسترسی‌ها: {total}\nمدیران: {admins}\nمهمان‌ها: {guests}\nرویدادهای ثبت‌شده: {events}"
    )

async def lock_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    actor = update.effective_user
    if not actor or actor.id != OWNER_ID:
        return await deny(update, "فقط مالک می‌تواند قفل امنیتی را تغییر دهد.")
    set_locked(True)
    log_event(actor.id, "security_lock_on")
    await update.effective_message.reply_text("🔒 حالت قفل امنیتی فعال شد.")

async def unlock_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    actor = update.effective_user
    if not actor or actor.id != OWNER_ID:
        return await deny(update, "فقط مالک می‌تواند قفل امنیتی را تغییر دهد.")
    set_locked(False)
    log_event(actor.id, "security_lock_off")
    await update.effective_message.reply_text("🔓 حالت قفل امنیتی غیرفعال شد.")

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    role = role_of(user.id) if user else None
    common = "/start\n/panel\n/id\n/help"
    if role == "owner":
        common += "\n/admin USER_ID\n/guest USER_ID\n/revoke USER_ID\n/users\n/stats\n/lock\n/unlock"
    elif role == "admin":
        common += "\n/guest USER_ID\n/revoke USER_ID\n/users\n/stats"
    await update.effective_message.reply_text("دستورات:\n" + common)

async def post_init(app: Application):
    init_db()
    await app.bot.set_my_commands([
        BotCommand("start", "شروع ربات"),
        BotCommand("panel", "باز کردن پنل"),
        BotCommand("id", "نمایش شناسه تلگرام"),
        BotCommand("help", "راهنما"),
    ])
    log.info("Shiraz Call Engine management bot started.")

def main():
    init_db()
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("panel", panel))
    app.add_handler(CommandHandler("id", my_id))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("guest", guest))
    app.add_handler(CommandHandler("admin", add_admin))
    app.add_handler(CommandHandler("revoke", revoke))
    app.add_handler(CommandHandler("users", users))
    app.add_handler(CommandHandler("stats", stats))
    app.add_handler(CommandHandler("lock", lock_cmd))
    app.add_handler(CommandHandler("unlock", unlock_cmd))
    app.add_handler(CallbackQueryHandler(callback_handler))

    log.info("Starting polling...")
    app.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
