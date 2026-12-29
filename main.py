from pyrogram import idle

from bot import app
from plugins.hello import *
from utils.message_cleanup import start_cleanup_worker, stop_cleanup_worker


"""
# Esta función reemplaza a la original de Pyrogram para que entienda los IDs nuevos.
def get_peer_type_new(peer_id: int) -> str:
    peer_id_str = str(peer_id)
    if not peer_id_str.startswith("-"):
        return "user"
    elif peer_id_str.startswith(("-1001", "-1002")):
        return "channel"
    elif peer_id_str.startswith("-100"):
        return "channel"
    else:
        return "chat"
"""


async def run():
    await app.start()
    try:
        await start_cleanup_worker(app)
        print("Userbot online :D", flush=True)
        await idle()
    finally:
        await stop_cleanup_worker()
        await app.stop()
        print("Userbot stopped by user :[", flush=True)


if __name__ == "__main__":
    from config import Config

    if not Config.API_ID or not Config.API_HASH or not Config.SESSION_STRING:
        raise SystemExit(
            "Missing Telegram credentials. Set API_ID, API_HASH and SESSION_STRING in .env."
        )

    import asyncio
    asyncio.run(run())
