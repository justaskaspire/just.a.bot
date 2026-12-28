import asyncio
import logging

from pyrogram import filters
from pyrogram.errors import FloodWait

from bot import app
from config import Config

log = logging.getLogger(__name__)

# Automatic copying is optional. Do not register a handler until both ends
# are configured. chat() takes chat IDs as positional arguments, not one list.
SOURCE_CHAT_IDS = Config.AUTO_COPY_SOURCE_CHAT_IDS
DEST_CHAT_ID = Config.AUTO_COPY_DEST_CHAT_ID


async def _copy_message(client, message):
    """Copy one incoming media message, retrying once after Telegram FloodWait."""
    try:
        await client.copy_message(
            chat_id=DEST_CHAT_ID,
            from_chat_id=message.chat.id,
            message_id=message.id,
        )
    except FloodWait as exc:
        wait_seconds = max(1, int(exc.value))
        log.warning(
            "Auto-copy flood wait: source=%s message=%s wait=%ss",
            message.chat.id,
            message.id,
            wait_seconds,
        )
        await asyncio.sleep(wait_seconds)
        await client.copy_message(
            chat_id=DEST_CHAT_ID,
            from_chat_id=message.chat.id,
            message_id=message.id,
        )


if SOURCE_CHAT_IDS and DEST_CHAT_ID:
    @app.on_message(filters.chat(*SOURCE_CHAT_IDS) & filters.media)
    async def send_copychanne(client, message):
        try:
            await _copy_message(client, message)
            log.info(
                "Auto-copy successful: source=%s message=%s destination=%s",
                message.chat.id,
                message.id,
                DEST_CHAT_ID,
            )
        except Exception:
            log.exception(
                "Auto-copy failed: source=%s message=%s destination=%s",
                getattr(message.chat, "id", None),
                getattr(message, "id", None),
                DEST_CHAT_ID,
            )
else:
    log.info(
        "Auto-copy disabled: configure AUTO_COPY_SOURCE_CHAT_IDS and "
        "AUTO_COPY_DEST_CHAT_ID to enable it."
    )
