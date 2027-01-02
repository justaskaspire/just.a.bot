"""Delete recent messages or the full chat history with text confirmation."""
import asyncio
import logging

from pyrogram import filters
from pyrogram.enums import ParseMode
from pyrogram.types import Message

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
    except Exception:
        _LOG.exception("Could not finish deleting chat history %s", chat_id)
        errors += len(batch) or 1
    return deleted, errors

async def _delete_recent(client, chat_id, count, command_id):
    message_ids = []
    try:
        async for item in client.get_chat_history(chat_id):
            if item.id == command_id:
                continue
            message_ids.append(item.id)
            if len(message_ids) >= count:
                break
    except Exception:
        _LOG.exception("Could not collect recent messages in chat %s", chat_id)
        return 0, len(message_ids) or 1

    deleted, errors = await _delete_ids(client, chat_id, message_ids)
    return deleted, errors


async def _expire_prompt(client, chat_id, command_id, prompt_id):
    try:
        await asyncio.sleep(_CONFIRM_TIMEOUT)
        pending = _PENDING.get(chat_id)
        if not pending or pending["prompt_id"] != prompt_id:
            return
        _PENDING.pop(chat_id, None)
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


async def _remove_command(client, message):
    try:
        await client.delete_messages(message.chat.id, [message.id])
    except Exception:
        pass


@app.on_message(filters.me & filters.command("del", prefixes=P))
async def cmd_delete_messages(client, msg: Message):
    args = msg.text.split(maxsplit=1)
    value = args[1].strip().lower() if len(args) == 2 else ""

    if value == "all":
        old = _PENDING.pop(msg.chat.id, None)
        if old:
            old["task"].cancel()
        prompt = await msg.reply_text(
            "⚠️ DELETE ALL MESSAGES\n\n"
            "This will delete the entire message history in this chat.\n\n"
            f"To proceed, send <code>{P}del confirm</code>.\n"
            f"To stop, send <code>{P}del cancel</code>.\n\n"
            "You have 60 seconds to confirm.",
            parse_mode=ParseMode.HTML,
        )
        task = asyncio.create_task(
            _expire_prompt(client, msg.chat.id, msg.id, prompt.id)
        )
        _PENDING[msg.chat.id] = {
            "command_id": msg.id,
            "prompt_id": prompt.id,
            "task": task,
        }
        return

    if value in {"confirm", "cancel"}:
        pending = _PENDING.get(msg.chat.id)
        if not pending:
            result = await msg.edit_text("No pending deletion. Send <code>.del all</code> first.", parse_mode=ParseMode.HTML)
            schedule_message_delete(result, delay=10)
            return

        _PENDING.pop(msg.chat.id, None)
        pending["task"].cancel()
        await _remove_command(client, msg)

        if value == "cancel":
            try:
                await client.delete_messages(msg.chat.id, [pending["command_id"]])
            except Exception:
                pass
            try:
                prompt = await client.get_messages(msg.chat.id, pending["prompt_id"])
                await prompt.edit_text("❌ Deletion cancelled.")
                schedule_message_delete(prompt, delay=10)
            except Exception:
                pass
            return

        try:
            prompt = await client.get_messages(msg.chat.id, pending["prompt_id"])
            await prompt.edit_text("🗑 Deleting chat history…")
        except Exception:
            prompt = None

        deleted, errors = await _delete_history(client, msg.chat.id)
        result = await client.send_message(
            msg.chat.id,
            f"🗑 Finished. Deleted: {deleted} messages"
            + (f"\n⚠️ Failed: {errors}" if errors else ""),
        )
        schedule_message_delete(result, delay=10)
        return

    if not value:
        result = await msg.edit_text(
            f"Usage: <code>{P}del N</code>, <code>{P}del all</code>, "
            f"<code>{P}del confirm</code> or <code>{P}del cancel</code>",
            parse_mode=ParseMode.HTML,
        )
        schedule_message_delete(result, delay=10)
        return

    try:
        count = int(value)
        if count <= 0:
            raise ValueError
    except ValueError:
        result = await msg.edit_text("Enter a positive number or use <code>all</code>.", parse_mode=ParseMode.HTML)
        schedule_message_delete(result, delay=10)
        return

    deleted, errors = await _delete_recent(
        client, msg.chat.id, count, msg.id
    )
    await _remove_command(client, msg)
    result = await client.send_message(
        msg.chat.id,
        f"🗑 Deleted: {deleted} messages" + (f"\n⚠️ Failed: {errors}" if errors else ""),
    )
    schedule_message_delete(result, delay=10)
