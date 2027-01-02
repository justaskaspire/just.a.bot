"""Delete recent messages or the full chat history with confirmation."""
import asyncio
import logging

from pyrogram import filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot import app
from config import Config
from utils.message_cleanup import schedule_message_delete

P = Config.CMD_PREFIX
_LOG = logging.getLogger(__name__)
_CONFIRM_TIMEOUT = 60
_BATCH_SIZE = 100
_PENDING = {}


async def _delete_ids(client, chat_id, message_ids):
    deleted = errors = 0
    for start in range(0, len(message_ids), _BATCH_SIZE):
        batch = message_ids[start:start + _BATCH_SIZE]
        try:
            result = await client.delete_messages(chat_id, batch)
            deleted += result if isinstance(result, int) else (len(batch) if result else 0)
        except Exception as exc:
            if type(exc).__name__ == "FloodWait":
                wait_seconds = max(1, int(getattr(exc, "value", 1)))
                _LOG.warning(
                    "Telegram rate limit in chat %s. Retrying after %s seconds.",
                    chat_id,
                    wait_seconds,
                )
                await asyncio.sleep(wait_seconds)
                try:
                    result = await client.delete_messages(chat_id, batch)
                    deleted += result if isinstance(result, int) else (len(batch) if result else 0)
                    continue
                except Exception as retry_exc:
                    exc = retry_exc
            errors += len(batch)
            _LOG.warning("Message deletion failed in chat %s: %s", chat_id, exc)
    return deleted, errors


async def _delete_history(client, chat_id, limit=0):
    batch = []
    deleted = errors = 0
    try:
        async for item in client.get_chat_history(chat_id, limit=limit):
            batch.append(item.id)
            if len(batch) >= _BATCH_SIZE:
                done, failed = await _delete_ids(client, chat_id, batch)
                deleted += done
                errors += failed
                batch.clear()
        if batch:
            done, failed = await _delete_ids(client, chat_id, batch)
            deleted += done
            errors += failed
    except Exception as exc:
        _LOG.exception("Could not finish deleting chat history %s", chat_id)
        errors += len(batch) or 1
    return deleted, errors


async def _expire_prompt(client, chat_id, prompt_id, command_id):
    try:
        await asyncio.sleep(_CONFIRM_TIMEOUT)
        try:
            await client.delete_messages(chat_id, [command_id])
        except Exception:
            pass
        try:
            prompt = await client.get_messages(chat_id, prompt_id)
            await prompt.edit_text("⌛ Deletion confirmation expired.")
            schedule_message_delete(prompt, delay=10)
        except Exception:
            pass
    except asyncio.CancelledError:
        raise
    finally:
        _PENDING.pop((chat_id, prompt_id), None)


@app.on_message(filters.me & filters.command("del", prefixes=P))
async def cmd_delete_messages(client, msg: Message):
    args = msg.text.split(maxsplit=1)
    if len(args) != 2 or not args[1].strip():
        result = await msg.edit_text(
            f"Usage: <code>{P}del N</code> or <code>{P}del all</code>",
            parse_mode="html",
        )
        schedule_message_delete(result, delay=10)
        return

    value = args[1].strip().lower()
    if value == "all":
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ Confirm", callback_data=f"da:c:{msg.id}"),
                InlineKeyboardButton("❌ Cancel", callback_data=f"da:x:{msg.id}"),
            ]
        ])
        prompt = await msg.reply_text(
            "⚠️ DELETE ALL MESSAGES\n\n"
            "Are you sure you want to delete ALL messages in this chat?\n\n"
            "This action cannot be undone.\n"
            "Confirmation expires in 60 seconds.",
            reply_markup=keyboard,
        )
        task = asyncio.create_task(
            _expire_prompt(client, msg.chat.id, prompt.id, msg.id)
        )
        _PENDING[(msg.chat.id, prompt.id)] = task
        return

    try:
        count = int(value)
        if count <= 0:
            raise ValueError
    except ValueError:
        result = await msg.edit_text("Enter a positive number or use <code>all</code>.", parse_mode="html")
        schedule_message_delete(result, delay=10)
        return

    deleted, errors = await _delete_history(client, msg.chat.id, limit=count)
    result = await client.send_message(
        msg.chat.id,
        f"🗑 Deleted: {deleted} messages" + (f"\n⚠️ Failed: {errors}" if errors else ""),
    )
    schedule_message_delete(result, delay=10)


@app.on_callback_query(filters.regex(r"^da:[cx]:\d+$"))
async def delete_all_callback(client, query):
    if query.from_user.id != (await client.get_me()).id:
        await query.answer("Only the account owner can confirm this action.", show_alert=True)
        return

    action, command_id = query.data.split(":")[1:]
    prompt = query.message
    key = (prompt.chat.id, prompt.id)
    task = _PENDING.pop(key, None)
    if task:
        task.cancel()

    await query.answer()
    if action == "x":
        try:
            await client.delete_messages(prompt.chat.id, [int(command_id)])
        except Exception:
            pass
        await prompt.edit_text("❌ Deletion cancelled.")
        schedule_message_delete(prompt, delay=10)
        return

    await prompt.edit_text("🗑 Deleting chat history…")
    deleted, errors = await _delete_history(client, prompt.chat.id)
    result = await client.send_message(
        prompt.chat.id,
        f"🗑 Finished. Deleted: {deleted} messages"
        + (f"\n⚠️ Failed: {errors}" if errors else ""),
    )
    schedule_message_delete(result, delay=10)
