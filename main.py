import asyncio

from bot import app
from plugins.hello import *
from pyrogram import idle
from utils.disk_monitor import start_disk_monitor, stop_disk_monitor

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


async def run_bot():
    await app.start()
    start_disk_monitor(app)
    try:
        await idle()
    finally:
        await stop_disk_monitor()
        await app.stop()


if __name__ == "__main__":
    from config import Config

    if not Config.API_ID or not Config.API_HASH or not Config.SESSION_STRING:
        raise SystemExit(
            "Missing Telegram credentials. Set API_ID, API_HASH and SESSION_STRING in .env."
        )

    print("Userbot online :D")
    asyncio.run(run_bot())
    print("Userbot stopped by user :[")
