from pyrogram import idle

from bot import app
from download_server import start_download_server, stop_download_server
from plugins.hello import *
from terminal.bridge import bridge
from utils.message_cleanup import start_cleanup_worker, stop_cleanup_worker


STARTUP_BANNER = """
\033[1;36m
             ◈  just.a.bot
\033[0m
\033[1;37m       YOUR TELEGRAM WORKSPACE\033[0m
\033[1;90m       ─────────────────────────\033[0m
\033[1;32m              ● ONLINE ●\033[0m
\033[1;90m       Telegram session connected\033[0m
\033[1;36m              EDITION 2027\033[0m
\033[1;90m       ─────────────────────────\033[0m
"""


async def run():
    await app.start()
    try:
        await start_download_server()
        await start_cleanup_worker(app)
        await bridge.start()
        print("◈ Terminal bridge online · local socket · permission 600", flush=True)
        print(STARTUP_BANNER, flush=True)
        await idle()
    finally:
        await bridge.stop()
        await stop_download_server()
        await stop_cleanup_worker()
        await app.stop()
        print("\033[1;33m🥂 just.a.bot · Session ended\033[0m", flush=True)


if __name__ == "__main__":
    from config import Config

    if not Config.API_ID or not Config.API_HASH or not Config.SESSION_STRING:
        raise SystemExit(
            "Missing Telegram credentials. Set API_ID, API_HASH and SESSION_STRING in .env."
        )

    import asyncio
    asyncio.run(run())
