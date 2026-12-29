from pyrogram import idle

from bot import app
from plugins.hello import *
from utils.message_cleanup import start_cleanup_worker, stop_cleanup_worker


async def run():
    await app.start()
    try:
        await start_cleanup_worker(app)
        print("🎆 just.a.bot | New Year 2027 edition | Online", flush=True)
        await idle()
    finally:
        await stop_cleanup_worker()
        await app.stop()
        print("🥂 just.a.bot | Session ended", flush=True)


if __name__ == "__main__":
    from config import Config

    if not Config.API_ID or not Config.API_HASH or not Config.SESSION_STRING:
        raise SystemExit(
            "Missing Telegram credentials. Set API_ID, API_HASH and SESSION_STRING in .env."
        )

    import asyncio
    asyncio.run(run())
