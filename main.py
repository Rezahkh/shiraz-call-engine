import os
import sqlite3
import logging
from datetime import datetime, timedelta, timezone

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, ContextTypes, filters
)

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO
)
log = logging.getLogger("shiraz-call-engine")

TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "7188212237"))
DB_PATH = os.getenv("DB_PATH", "bot_data.sqlite3")

def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            role TEXT NOT NULL,
            expires_at TEXT
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS groups (
            chat_id INTEGER PRIMARY KEY,
            title TEXT
        )""")

def role_of(user_id):
    if user_id == OWNER_ID:
        return "مالک"
    with db() as con:
        row = con.execute("SELECT role, expires_at FROM users WHERE user_id=?", (user_id,)).fetchone()
    if not row:
        return "مهمان"
    if row["role"] == "مهمان" and row["expires_at"]:
        if datetime.fromisoformat(row["expires_at"]) < datetime.now(timezone.utc):
            with db() as con:
                con.execute("DELETE FROM users WHERE user_id=?", (user_id,))
            return "مهمان"
    return row["role"]

def is_admin(user_id):
    return user_id == OWNER_ID or role_of(user_id) == "ادمین"

def panel_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("ثبت این گروه", callback_data="register_group")],
        [InlineKeyboardButton("گروه‌های ثبت‌شده", callback_data="groups")],
        [InlineKeyboardButton("راهنما", callback_data="help")]
    ])

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "سلام! به موتور مدیریت چت روم شیراز خوش آمدی 🌹\n\n"
        f"نقش شما: {role_of(update.effective_user.id)}\n"
        "از دکمه‌های زیر استفاده کن."
    )
    await update.effective_message.reply_text(text, reply_markup=panel_keyboard())

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "راهنمای ربات:\n"
        "• /start — پنل مدیریت\n"
        "• /id — نمایش شناسه عددی\n"
        "• /ثبت_مهمان شناسه — افزودن مهمان ۲۴ ساعته (فقط مالک)\n"
        "• /ثبت_ادمین شناسه — افزودن ادمین (فقط مالک)\n"
        "• /حذف_دسترسی شناسه — حذف دسترسی (فقط مالک)\n\n"
        "برای ثبت گروه، ربات را به گروه اضافه کن و دکمه «ثبت این گروه» را در همان گروه بزن.\n"
        "توجه: این نسخه پنل و مدیریت دسترسی را اجرا می‌کند؛ اتصال واقعی به تماس صوتی و پخش موسیقی هنوز به تنظیم و آزمایش حساب صوتی تلگرام نیاز دارد."
    )

async def id_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(f"شناسه شما: {update.effective_user.id}")

async def add_user(update: Update, context: ContextTypes.DEFAULT_TYPE, role: str):
    if update.effective_user.id != OWNER_ID:
        await update.effective_message.reply_text("فقط مالک اجازه انجام این کار را دارد.")
        return
    if not context.args or not context.args[0].isdigit():
        await update.effective_message.reply_text("شناسه عددی کاربر را بعد از دستور وارد کن.")
        return
    uid = int(context.args[0])
    expiry = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat() if role == "مهمان" else None
    with db() as con:
        con.execute(
            "INSERT OR REPLACE INTO users(user_id, role, expires_at) VALUES(?,?,?)",
            (uid, role, expiry)
        )
    await update.effective_message.reply_text(f"دسترسی «{role}» برای کاربر {uid} ثبت شد.")

async def guest_cmd(update, context):
    await add_user(update, context, "مهمان")

async def admin_cmd(update, context):
    await add_user(update, context, "ادمین")

async def revoke_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != OWNER_ID:
        await update.effective_message.reply_text("فقط مالک اجازه انجام این کار را دارد.")
        return
    if not context.args or not context.args[0].isdigit():
        await update.effective_message.reply_text("شناسه عددی کاربر را بعد از دستور وارد کن.")
        return
    uid = int(context.args[0])
    with db() as con:
        con.execute("DELETE FROM users WHERE user_id=?", (uid,))
    await update.effective_message.reply_text(f"دسترسی کاربر {uid} حذف شد.")

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if q.data == "help":
        await q.edit_message_text(
            "برای ثبت گروه، ربات را به گروه اضافه کن و دکمه «ثبت این گروه» را همان‌جا بزن.\n"
            "مدیریت دسترسی: /ثبت_مهمان شناسه ، /ثبت_ادمین شناسه ، /حذف_دسترسی شناسه"
        )
    elif q.data == "register_group":
        chat = q.message.chat
        if chat.type == "private":
            await q.edit_message_text("برای ثبت گروه، پنل را داخل همان گروه باز کن.")
            return
        if not is_admin(q.from_user.id):
            await q.edit_message_text("فقط مالک یا ادمین می‌تواند گروه را ثبت کند.")
            return
        with db() as con:
            con.execute("INSERT OR REPLACE INTO groups(chat_id, title) VALUES(?,?)",
                        (chat.id, chat.title or "گروه بدون نام"))
        await q.edit_message_text(f"گروه «{chat.title}» ثبت شد.")
    elif q.data == "groups":
        with db() as con:
            rows = con.execute("SELECT chat_id, title FROM groups ORDER BY title").fetchall()
        if not rows:
            await q.edit_message_text("هنوز گروهی ثبت نشده است.")
        else:
            lines = ["گروه‌های ثبت‌شده:"]
            lines += [f"• {r['title']} — {r['chat_id']}" for r in rows]
            await q.edit_message_text("\n".join(lines))

async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (update.effective_message.text or "").strip()
    if text in ("پنل", "منو", "شروع"):
        await start(update, context)
    elif text in ("راهنما", "کمک"):
        await help_cmd(update, context)
    elif text in ("باز کردن کال", "بستن کال", "جستجوی آهنگ", "توقف موسیقی"):
        await update.effective_message.reply_text(
            "این فرمان در پنل فعلی هنوز به موتور تماس صوتی وصل نشده؛ برای جلوگیری از پیام موفقیتِ اشتباه، اجرا نشد."
        )

def main():
    if not TOKEN:
        raise RuntimeError("متغیر BOT_TOKEN در Railway تنظیم نشده است.")
    init_db()
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("id", id_cmd))
    app.add_handler(CommandHandler("ثبت_مهمان", guest_cmd))
    app.add_handler(CommandHandler("ثبت_ادمین", admin_cmd))
    app.add_handler(CommandHandler("حذف_دسترسی", revoke_cmd))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    log.info("Shiraz Call Engine bot is starting...")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
