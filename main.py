import os, re, sqlite3, logging, asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from functools import wraps

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    ContextTypes, filters
)

TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "0") or 0)
DB_PATH = os.getenv("DB_PATH", "data.sqlite3")
MEDIA_DIR = Path(os.getenv("MEDIA_DIR", "media"))
MEDIA_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s"
)
log = logging.getLogger("shiraz-call-engine")


def db():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(
            user_id INTEGER PRIMARY KEY,
            role TEXT NOT NULL,
            expires_at TEXT,
            added_by INTEGER,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS groups(
            chat_id INTEGER PRIMARY KEY,
            title TEXT,
            added_by INTEGER,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS requests(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            chat_id INTEGER,
            file_id TEXT,
            file_path TEXT,
            title TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS play_queue(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            file_path TEXT NOT NULL,
            title TEXT,
            status TEXT NOT NULL DEFAULT 'queued',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS events(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            action TEXT,
            detail TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
        """)
        if OWNER_ID:
            c.execute(
                "INSERT OR REPLACE INTO users(user_id,role,expires_at,added_by,created_at) VALUES(?,?,?,?,?)",
                (OWNER_ID, "owner", None, OWNER_ID, now())
            )


def now():
    return datetime.now(timezone.utc).isoformat()


def log_event(user_id, action, detail=""):
    with db() as c:
        c.execute("INSERT INTO events(user_id,action,detail,created_at) VALUES(?,?,?,?)",
                  (user_id, action, detail[:500], now()))


def role_of(user_id):
    with db() as c:
        row = c.execute("SELECT role,expires_at FROM users WHERE user_id=?", (user_id,)).fetchone()
    if not row:
        return None
    if row["role"] == "guest" and row["expires_at"]:
        try:
            if datetime.fromisoformat(row["expires_at"]) <= datetime.now(timezone.utc):
                with db() as c:
                    c.execute("DELETE FROM users WHERE user_id=? AND role='guest'", (user_id,))
                return None
        except Exception:
            return None
    return row["role"]


def is_admin(user_id):
    return role_of(user_id) in ("owner", "admin")


def private_only(func):
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if update.effective_chat and update.effective_chat.type != "private":
            if update.message:
                await update.message.reply_text("برای مدیریت، در گفت‌وگوی خصوصی ربات دستور بده.")
            return
        return await func(update, context)
    return wrapper


def allowed(func):
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        uid = update.effective_user.id if update.effective_user else 0
        if not role_of(uid):
            msg = update.effective_message
            if msg:
                await msg.reply_text("دسترسی نداری. از مالک ربات درخواست دسترسی کن.")
            return
        return await func(update, context)
    return wrapper


def panel_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 آمار", callback_data="stats"),
         InlineKeyboardButton("👥 گروه‌ها", callback_data="groups")],
        [InlineKeyboardButton("🎵 صف پخش", callback_data="queue"),
         InlineKeyboardButton("🎼 درخواست‌ها", callback_data="requests")],
        [InlineKeyboardButton("ℹ️ راهنما", callback_data="help")]
    ])


@private_only
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if role_of(uid) is None and uid == OWNER_ID:
        with db() as c:
            c.execute("INSERT OR REPLACE INTO users VALUES(?,?,?,?,?)",
                      (uid, "owner", None, uid, now()))
    if not role_of(uid):
        await update.message.reply_text(
            f"سلام! شناسه تلگرام تو: {uid}\nبرای دریافت دسترسی، این شناسه را برای مالک بفرست."
        )
        return
    await update.message.reply_text(
        "🎙 Shiraz Call Engine\nپنل مدیریت و درخواست موسیقی",
        reply_markup=panel_keyboard()
    )


@private_only
@allowed
async def panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("پنل اصلی:", reply_markup=panel_keyboard())


@private_only
@allowed
async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "دستورها:\n"
        "/panel - پنل\n"
        "/id - شناسه خودت\n"
        "/addgroup - افزودن گروه (ربات باید در گروه باشد؛ دستور را در گروه بفرست)\n"
        "/groups - فهرست گروه‌ها\n"
        "/guest USER_ID - دسترسی مهمان ۲۴ ساعته (مالک/ادمین)\n"
        "/admin USER_ID - ادمین کردن (فقط مالک)\n"
        "/revoke USER_ID - لغو دسترسی (فقط مالک)\n"
        "/users - فهرست کاربران (مالک/ادمین)\n"
        "/play CHAT_ID - پخش اولین فایل صف در گروه (نیازمند موتور صوتی)\n"
        "/skip CHAT_ID - رد آهنگ جاری/بعدی (نیازمند موتور صوتی)\n"
        "/stop CHAT_ID - توقف پخش (نیازمند موتور صوتی)\n\n"
        "درخواست آهنگ: فایل صوتی را در خصوصی برای ربات بفرست. درخواست برای تأیید ادمین می‌رود."
    )
    await update.message.reply_text(text)


@private_only
async def id_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(f"شناسه تلگرام شما: {update.effective_user.id}")


async def addgroup(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    user = update.effective_user
    if chat.type == "private":
        await update.message.reply_text("این دستور را داخل گروهی که ربات در آن عضو است بفرست.")
        return
    if not is_admin(user.id):
        await update.message.reply_text("فقط ادمین‌های مجاز می‌توانند گروه اضافه کنند.")
        return
    title = chat.title or str(chat.id)
    with db() as c:
        c.execute("INSERT OR REPLACE INTO groups(chat_id,title,added_by,created_at) VALUES(?,?,?,?)",
                  (chat.id, title, user.id, now()))
    log_event(user.id, "add_group", f"{chat.id} {title}")
    await update.message.reply_text(f"✅ گروه ثبت شد: {title}\nشناسه: {chat.id}")


@private_only
@allowed
async def groups_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    with db() as c:
        rows = c.execute("SELECT chat_id,title FROM groups ORDER BY created_at DESC").fetchall()
    if not rows:
        await update.message.reply_text("هنوز گروهی ثبت نشده. ربات را به گروه اضافه کن و /addgroup را در گروه بفرست.")
        return
    await update.message.reply_text("\n".join(f"• {r['title']} — `{r['chat_id']}`" for r in rows),
                                    parse_mode="Markdown")


@private_only
@allowed
async def users_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if role_of(update.effective_user.id) not in ("owner", "admin"):
        return await update.message.reply_text("فقط مالک و ادمین.")
    with db() as c:
        rows = c.execute("SELECT user_id,role,expires_at FROM users ORDER BY role,user_id").fetchall()
    lines = [f"{r['user_id']} — {r['role']}" + (f" تا {r['expires_at']}" if r['expires_at'] else "") for r in rows]
    await update.message.reply_text("\n".join(lines) if lines else "فهرست خالی است.")


@private_only
@allowed
async def guest_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if role_of(update.effective_user.id) not in ("owner", "admin"):
        return await update.message.reply_text("فقط مالک و ادمین.")
    if not context.args or not context.args[0].isdigit():
        return await update.message.reply_text("روش استفاده: /guest USER_ID")
    target = int(context.args[0])
    expiry = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()
    with db() as c:
        c.execute("INSERT OR REPLACE INTO users VALUES(?,?,?,?,?)",
                  (target, "guest", expiry, update.effective_user.id, now()))
    log_event(update.effective_user.id, "grant_guest", str(target))
    await update.message.reply_text(f"✅ دسترسی مهمان برای {target} به مدت ۲۴ ساعت فعال شد.")


@private_only
@allowed
async def admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if role_of(update.effective_user.id) != "owner":
        return await update.message.reply_text("فقط مالک می‌تواند ادمین تعیین کند.")
    if not context.args or not context.args[0].isdigit():
        return await update.message.reply_text("روش استفاده: /admin USER_ID")
    target = int(context.args[0])
    with db() as c:
        c.execute("INSERT OR REPLACE INTO users VALUES(?,?,?,?,?)",
                  (target, "admin", None, update.effective_user.id, now()))
    log_event(update.effective_user.id, "grant_admin", str(target))
    await update.message.reply_text(f"✅ کاربر {target} ادمین شد.")


@private_only
@allowed
async def revoke_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if role_of(update.effective_user.id) != "owner":
        return await update.message.reply_text("فقط مالک.")
    if not context.args or not context.args[0].isdigit():
        return await update.message.reply_text("روش استفاده: /revoke USER_ID")
    target = int(context.args[0])
    if target == OWNER_ID:
        return await update.message.reply_text("دسترسی مالک قابل لغو نیست.")
    with db() as c:
        c.execute("DELETE FROM users WHERE user_id=?", (target,))
    log_event(update.effective_user.id, "revoke", str(target))
    await update.message.reply_text(f"دسترسی {target} لغو شد.")


async def handle_audio(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if update.effective_chat.type != "private":
        return
    if not role_of(user.id):
        return await update.message.reply_text("برای ارسال درخواست آهنگ، ابتدا باید دسترسی مهمان یا ادمین داشته باشی.")
    media = update.message.audio or update.message.voice or update.message.document
    if not media:
        return
    filename = getattr(media, "file_name", None) or f"track_{update.message.message_id}.audio"
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", filename)[:80]
    path = MEDIA_DIR / f"{user.id}_{update.message.message_id}_{safe}"
    tgfile = await context.bot.get_file(media.file_id)
    await tgfile.download_to_drive(custom_path=str(path))
    title = getattr(media, "title", None) or filename
    with db() as c:
        cur = c.execute(
            "INSERT INTO requests(user_id,file_id,file_path,title,status,created_at) VALUES(?,?,?,?,?,?)",
            (user.id, media.file_id, str(path), title, "pending", now())
        )
        req_id = cur.lastrowid
    log_event(user.id, "music_request", f"{req_id} {title}")
    await update.message.reply_text(f"🎵 درخواستت ثبت شد.\nشماره درخواست: {req_id}\nپس از تأیید ادمین وارد صف پخش می‌شود.")
    await notify_admins(context, f"🎼 درخواست آهنگ جدید\nاز: {user.full_name}\nآهنگ: {title}\nشناسه درخواست: {req_id}",
                        InlineKeyboardMarkup([[
                            InlineKeyboardButton("✅ تأیید", callback_data=f"approve:{req_id}"),
                            InlineKeyboardButton("❌ رد", callback_data=f"reject:{req_id}")
                        ]]))


async def notify_admins(context, message, markup=None):
    with db() as c:
        ids = [r["user_id"] for r in c.execute("SELECT user_id FROM users WHERE role IN ('owner','admin')")]
    for uid in ids:
        try:
            await context.bot.send_message(uid, message, reply_markup=markup)
        except Exception as e:
            log.info("Cannot notify %s: %s", uid, e)


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    role = role_of(uid)
    data = q.data
    if data.startswith(("approve:", "reject:")):
        if role not in ("owner", "admin"):
            return await q.edit_message_text("اجازه انجام این کار را نداری.")
        action, raw_id = data.split(":", 1)
        req_id = int(raw_id)
        with db() as c:
            req = c.execute("SELECT * FROM requests WHERE id=? AND status='pending'", (req_id,)).fetchone()
            if not req:
                return await q.edit_message_text("این درخواست قبلاً بررسی شده یا وجود ندارد.")
            if action == "reject":
                c.execute("UPDATE requests SET status='rejected' WHERE id=?", (req_id,))
                result = "❌ درخواست رد شد."
            else:
                groups = c.execute("SELECT chat_id FROM groups ORDER BY created_at DESC").fetchall()
                if not groups:
                    return await q.edit_message_text("ابتدا یک گروه ثبت کن: ربات را به گروه اضافه کن و /addgroup بفرست.")
                # Add approved item to every registered group queue.
                for g in groups:
                    c.execute("INSERT INTO play_queue(chat_id,file_path,title,status,created_at) VALUES(?,?,?,?,?)",
                              (g["chat_id"], req["file_path"], req["title"], "queued", now()))
                c.execute("UPDATE requests SET status='approved' WHERE id=?", (req_id,))
                result = "✅ درخواست تأیید شد و به صف گروه‌های ثبت‌شده اضافه شد."
        log_event(uid, action + "_request", str(req_id))
        try:
            await context.bot.send_message(req["user_id"], result)
        except Exception:
            pass
        return await q.edit_message_text(result)
    if not role:
        return await q.edit_message_text("دسترسی نداری.")
    if data == "stats":
        with db() as c:
            u = c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
            g = c.execute("SELECT COUNT(*) n FROM groups").fetchone()["n"]
            p = c.execute("SELECT COUNT(*) n FROM play_queue WHERE status='queued'").fetchone()["n"]
            r = c.execute("SELECT COUNT(*) n FROM requests WHERE status='pending'").fetchone()["n"]
        return await q.edit_message_text(f"📊 آمار\nکاربران: {u}\nگروه‌ها: {g}\nصف پخش: {p}\nدرخواست‌های منتظر: {r}")
    if data == "groups":
        with db() as c:
            rows = c.execute("SELECT chat_id,title FROM groups").fetchall()
        return await q.edit_message_text("\n".join(f"{r['title']} ({r['chat_id']})" for r in rows) or "گروهی ثبت نشده.")
    if data == "queue":
        with db() as c:
            rows = c.execute("SELECT id,chat_id,title,status FROM play_queue WHERE status='queued' ORDER BY id DESC LIMIT 15").fetchall()
        return await q.edit_message_text("\n".join(f"#{r['id']} | {r['title']} | {r['chat_id']}" for r in rows) or "صف خالی است.")
    if data == "requests":
        with db() as c:
            rows = c.execute("SELECT id,user_id,title FROM requests WHERE status='pending' ORDER BY id DESC LIMIT 15").fetchall()
        return await q.edit_message_text("\n".join(f"#{r['id']} | {r['title']} | از {r['user_id']}" for r in rows) or "درخواست منتظری نیست.")
    if data == "help":
        return await q.edit_message_text("برای درخواست آهنگ، فایل صوتی را در خصوصی بفرست. ادمین‌ها تأیید می‌کنند. برای افزودن گروه، /addgroup را در گروه بفرست.")


@private_only
@allowed
async def direct_play(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if role_of(update.effective_user.id) not in ("owner", "admin"):
        return await update.message.reply_text("فقط مالک و ادمین.")
    if not context.args or not context.args[0].lstrip("-").isdigit():
        return await update.message.reply_text("روش استفاده: /play CHAT_ID")
    chat_id = int(context.args[0])
    with db() as c:
        row = c.execute("SELECT id,file_path,title FROM play_queue WHERE chat_id=? AND status='queued' ORDER BY id LIMIT 1", (chat_id,)).fetchone()
        if not row:
            return await update.message.reply_text("صف این گروه خالی است.")
        c.execute("UPDATE play_queue SET status='sent_to_engine' WHERE id=?", (row["id"],))
    # The voice engine watches this table and starts playback.
    await update.message.reply_text(f"🎵 آهنگ به موتور صوتی سپرده شد: {row['title']}\nاگر نشست صوتی تنظیم نشده باشد، پخش انجام نمی‌شود.")


@private_only
@allowed
async def queue_skip(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if role_of(update.effective_user.id) not in ("owner", "admin"):
        return await update.message.reply_text("فقط مالک و ادمین.")
    if not context.args:
        return await update.message.reply_text("روش استفاده: /skip CHAT_ID")
    try: chat_id = int(context.args[0])
    except ValueError: return await update.message.reply_text("شناسه گروه نامعتبر است.")
    with db() as c:
        c.execute("UPDATE play_queue SET status='skipped' WHERE id=(SELECT id FROM play_queue WHERE chat_id=? AND status='queued' ORDER BY id LIMIT 1)", (chat_id,))
    await update.message.reply_text("آهنگ بعدی از صف رد شد.")


@private_only
@allowed
async def stop_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if role_of(update.effective_user.id) not in ("owner", "admin"):
        return await update.message.reply_text("فقط مالک و ادمین.")
    if not context.args:
        return await update.message.reply_text("روش استفاده: /stop CHAT_ID")
    try: chat_id = int(context.args[0])
    except ValueError: return await update.message.reply_text("شناسه گروه نامعتبر است.")
    with db() as c:
        c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (f"stop:{chat_id}", now()))
    await update.message.reply_text("فرمان توقف برای موتور صوتی ثبت شد. (نیازمند راه‌اندازی نشست صوتی)")


async def post_init(app):
    init_db()
    log.info("Shiraz Call Engine bot started")


def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN is missing. Set it in Railway Variables.")
    if not OWNER_ID:
        raise RuntimeError("OWNER_ID is missing. Set it in Railway Variables.")
    init_db()
    app = Application.builder().token(TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("panel", panel))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("id", id_cmd))
    app.add_handler(CommandHandler("addgroup", addgroup))
    app.add_handler(CommandHandler("groups", groups_cmd))
    app.add_handler(CommandHandler("users", users_cmd))
    app.add_handler(CommandHandler("guest", guest_cmd))
    app.add_handler(CommandHandler("admin", admin_cmd))
    app.add_handler(CommandHandler("revoke", revoke_cmd))
    app.add_handler(CommandHandler("play", direct_play))
    app.add_handler(CommandHandler("skip", queue_skip))
    app.add_handler(CommandHandler("stop", stop_cmd))
    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_handler(MessageHandler(filters.AUDIO | filters.VOICE | filters.Document.AUDIO, handle_audio))
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
