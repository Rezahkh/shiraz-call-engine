"""
Optional Telegram group-call audio worker.

Requires a separate regular Telegram account session (MTProto), API_ID,
API_HASH and SESSION_STRING. This is not a second bot: users still control
everything from the Shiraz Call Engine bot. The user account is the audio
endpoint because Telegram Bot API bots cannot join group voice chats.

PyTgCalls API can change between releases. This worker is deliberately isolated
from main.py so the management bot can continue running if audio is not set up.
"""
import os, time, logging, sqlite3
from pathlib import Path

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("voice-engine")

DB_PATH = os.getenv("DB_PATH", "data.sqlite3")
API_ID = os.getenv("API_ID", "")
API_HASH = os.getenv("API_HASH", "")
SESSION_STRING = os.getenv("SESSION_STRING", "")
MEDIA_DIR = Path(os.getenv("MEDIA_DIR", "media"))

def db():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    return c

def main():
    if not (API_ID and API_HASH and SESSION_STRING):
        log.warning("Voice engine disabled: API_ID, API_HASH, SESSION_STRING are not all configured.")
        while True:
            time.sleep(3600)

    try:
        from pyrogram import Client
        from pyrogram import idle
        from pytgcalls import PyTgCalls
    except Exception:
        log.exception("Voice dependencies could not be imported.")
        raise

    client = Client(
        "shiraz_voice",
        api_id=int(API_ID),
        api_hash=API_HASH,
        session_string=SESSION_STRING,
        in_memory=True,
    )
    calls = PyTgCalls(client)
    client.start()
    calls.start()
    log.info("Voice engine connected. It can only play in calls the account can access.")

    active = set()
    try:
        while True:
            with db() as c:
                rows = c.execute(
                    "SELECT id,chat_id,file_path,title FROM play_queue "
                    "WHERE status='sent_to_engine' ORDER BY id LIMIT 10"
                ).fetchall()
                stops = c.execute(
                    "SELECT key FROM settings WHERE key LIKE 'stop:%'"
                ).fetchall()

            for row in rows:
                path = row["file_path"]
                chat_id = int(row["chat_id"])
                if not Path(path).exists():
                    with db() as c:
                        c.execute("UPDATE play_queue SET status='failed' WHERE id=?", (row["id"],))
                    continue
                try:
                    # PyTgCalls current documented interface: start client then play media by chat id.
                    calls.play(chat_id, path)
                    active.add(chat_id)
                    with db() as c:
                        c.execute("UPDATE play_queue SET status='playing' WHERE id=?", (row["id"],))
                    log.info("Playing %s in %s", row["title"], chat_id)
                except Exception as e:
                    log.exception("Could not play in %s: %s", chat_id, e)
                    with db() as c:
                        c.execute("UPDATE play_queue SET status='failed' WHERE id=?", (row["id"],))

            for s in stops:
                try:
                    chat_id = int(s["key"].split(":", 1)[1])
                    calls.stop(chat_id)
                    with db() as c:
                        c.execute("DELETE FROM settings WHERE key=?", (s["key"],))
                    active.discard(chat_id)
                except Exception:
                    log.exception("Stop command failed")

            time.sleep(2)
    finally:
        try: calls.stop()
        except Exception: pass
        try: client.stop()
        except Exception: pass

if __name__ == "__main__":
    main()
