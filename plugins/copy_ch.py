"""Optional automatic media copy with a destination loop guard."""
import asyncio

from pyrogram.filters import chat, media
from pyrogram.types import Message
from pyrogram.errors import FloodWait

from bot import app
from config import Config
from utils.p3_policy import should_auto_copy as _should_auto_copy
from utils.auto_copy import copy_media_if_allowed


SOURCE_CHAT_IDS = tuple(Config.AUTO_COPY_SOURCE_CHAT_IDS)
DESTINATION_CHAT_ID = Config.AUTO_COPY_DEST_CHAT_ID


def should_auto_copy(source_chat_id: int, destination_chat_id: int, message_chat_id: int) -> bool:
    """Reject disabled/misconfigured routes and messages already in the destination."""
    return _should_auto_copy(source_chat_id, destination_chat_id, SOURCE_CHAT_IDS, message_chat_id)


@app.on_message(chat(SOURCE_CHAT_IDS) & media)
async def send_copychanne(client, message: Message):
    source_chat_id = getattr(getattr(message, "chat", None), "id", None)
    if not should_auto_copy(source_chat_id, DESTINATION_CHAT_ID, source_chat_id):
        return
    try:
        await copy_media_if_allowed(client, message, DESTINATION_CHAT_ID, SOURCE_CHAT_IDS)
    except FloodWait as exc:
        await asyncio.sleep(exc.value)
        try:
            await message.copy(chat_id=DESTINATION_CHAT_ID)
        except Exception as error:
            print(f"Auto-copy failed after FloodWait for message {message.id}: {type(error).__name__}", flush=True)
    except Exception as error:
        print(f"Auto-copy failed for message {message.id}: {type(error).__name__}", flush=True)
