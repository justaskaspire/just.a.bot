from pyrogram import idle

from bot import app
from plugins.hello import *
from utils.message_cleanup import start_cleanup_worker, stop_cleanup_worker


NEW_YEAR_BANNER = """
\033[1;35m
██╗██╗   ██╗███████╗████████╗    █████╗     ██████╗  ██████╗ ████████╗
██║██║   ██║██╔════╝╚══██╔══╝   ██╔══██╗    ██╔══██╗██╔═══██╗╚══██╔══╝
██║██║   ██║███████╗   ██║█████╗███████║    ██████╔╝██║   ██║   ██║
██║╚██╗ ██╔╝╚════██║   ██║╚════╝██╔══██║    ██╔══██╗██║   ██║   ██║
██║ ╚████╔╝ ███████║   ██║      ██║  ██║    ██████╔╝╚██████╔╝   ██║
╚═╝  ╚═══╝  ╚══════╝   ╚═╝      ╚═╝  ╚═╝    ╚═════╝  ╚═════╝    ╚═╝
\033[0m
\033[1;33m             ✨ HAPPY NEW YEAR 2027 ✨\033[0m
\033[1;36m        ═══════════════════════════════════════\033[0m
\033[1;32m                 ● USERBOT ONLINE ●\033[0m
\033[1;36m        Telegram connected  |  Services ready\033[0m
\033[1;33m        🎆  NEW YEAR EDITION 2027  🎆\033[0m
\033[1;36m        ═══════════════════════════════════════\033[0m
"""


async def run():
    await app.start()
    try:
        await start_cleanup_worker(app)
        print(NEW_YEAR_BANNER, flush=True)
        await idle()
    finally:
        await stop_cleanup_worker()
        await app.stop()
        print("\033[1;33m🥂 just.a.bot | Session ended\033[0m", flush=True)


if __name__ == "__main__":
    from config import Config

    if not Config.API_ID or not Config.API_HASH or not Config.SESSION_STRING:
        raise SystemExit(
            "Missing Telegram credentials. Set API_ID, API_HASH and SESSION_STRING in .env."
        )

    import asyncio
    asyncio.run(run())
