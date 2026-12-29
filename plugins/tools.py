"""Utility command handlers."""
import asyncio

from pyrogram import filters
from pyrogram.types import Message

from bot import app
from config import Config
from utils.jobs import cancel_active_and_pause
from utils.message_cleanup import schedule_message_delete

P = Config.CMD_PREFIX


@app.on_message(filters.me & filters.command("cancel", prefixes=P))
async def cmd_cancel(client, msg: Message):
    if not cancel_active_and_pause():
        result = await msg.edit("**There is no active operation.**")
        schedule_message_delete(result, delay=60)
        return
    await msg.delete()
