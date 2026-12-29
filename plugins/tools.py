"""Utility command handlers."""
import asyncio

from pyrogram import filters
from pyrogram.types import Message

from bot import app
from config import Config
from utils.jobs import cancel_active_and_pause

P = Config.CMD_PREFIX


@app.on_message(filters.me & filters.command("cancel", prefixes=P))
async def cmd_cancel(client, msg: Message):
    if not cancel_active_and_pause():
        await msg.edit("**There is no active operation.**")
        await asyncio.sleep(4)
        try:
            await msg.delete()
        except Exception:
            pass
        return
    await msg.delete()
