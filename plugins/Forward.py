"""Telegram message copy/forward commands with batching, cancellation and safe skips."""
import asyncio
import time

from pyrogram import filters
from pyrogram.errors import FloodWait
from pyrogram.types import Message

from bot import app
from config import Config
from utils.cancel_state import clear, is_cancelled, start_phase
from utils.helpers import parse_tg_url
from utils.status import command_status

P = Config.CMD_PREFIX
MAX_FORWARD = 200
BATCH_SIZE = 50


async def _wait_with_backoff(wait_time: int) -> None:
    remaining = max(0, int(wait_time))
    while remaining:
        step = min(5, remaining)
        await asyncio.sleep(step)
        remaining -= step


async def _valid_message_ids(client, source_chat, ids):
    """Fetch IDs in batches and exclude deleted/empty/service messages."""
    messages = await client.get_messages(source_chat, message_ids=ids)
    if not isinstance(messages, list):
        messages = [messages]
    valid = []
    for item in messages:
        if item is None or getattr(item, "empty", False):
            continue
        if getattr(item, "service", None):
            continue
        valid.append(item.id)
    return valid


async def _copy_one(client, destination, source, message_id):
    while True:
        try:
            result = await client.copy_message(
                chat_id=destination, from_chat_id=source, message_id=message_id
            )
            return result is not None
        except FloodWait as exc:
            await _wait_with_backoff(exc.value)
        except Exception as exc:
            print(f"Copy failed for message {message_id}: {type(exc).__name__}: {exc}")
            return False


async def _forward_batch(client, destination, source, message_ids):
    while True:
        try:
            result = await client.forward_messages(
                chat_id=destination, from_chat_id=source, message_ids=message_ids
            )
            if result is None:
                return 0
            if not isinstance(result, list):
                result = [result]
            return sum(item is not None for item in result)
        except FloodWait as exc:
            await _wait_with_backoff(exc.value)
        except Exception as exc:
            print(f"Forward batch failed: {type(exc).__name__}: {exc}")
            # A batch can contain one unavailable item; retry individually so
            # one deleted message does not discard the rest of the batch.
            success = 0
            for message_id in message_ids:
                while True:
                    try:
                        item = await client.forward_messages(
                            chat_id=destination,
                            from_chat_id=source,
                            message_ids=message_id,
                        )
                        success += int(item is not None)
                        break
                    except FloodWait as wait:
                        await _wait_with_backoff(wait.value)
                    except Exception:
                        break
            return success


def _progress(current, total, started, success, failed, skipped):
    elapsed = max(0.0, time.monotonic() - started)
    eta = elapsed * (total - current) / current if current else 0
    percent = current / total * 100 if total else 100
    filled = int(15 * current / total) if total else 15
    bar = "█" * filled + "░" * (15 - filled)
    return (
        f"📤 **Processing messages**\n\n`{bar}` **{percent:.1f}%**\n"
        f"Progress: **{current}/{total}**\n"
        f"Successful: **{success}** · Failed: **{failed}** · Skipped: **{skipped}**\n"
        f"Elapsed: **{int(elapsed)}s** · ETA: **~{int(eta)}s**\n\n"
        f"Send `{P}cancel` to stop."
    )


def _parse_args(msg):
    args = (msg.text or "").split()
    if len(args) < 2:
        raise ValueError("Usage: .ren <Telegram message URL> [end_id] or .renfull <URL> [end_id]")
    info = parse_tg_url(args[1])
    start_id = int(info["msg_id"])
    end_id = int(args[2]) if len(args) > 2 else start_id
    if start_id <= 0 or end_id < start_id:
        raise ValueError("end_id must be greater than or equal to the starting message ID.")
    total = min(end_id - start_id + 1, MAX_FORWARD)
    return info["chat_id"], start_id, total


async def _run_forward(client, msg, with_citation):
    destination = msg.chat.id
    user_id = client.me.id
    await msg.delete()
    try:
        source_chat, start_id, total = _parse_args(msg)
    except Exception as exc:
        await client.send_message(destination, f"❌ {exc}")
        return

    status = await client.send_message(
        destination,
        f"📡 Resolving source chat…\nRange: {start_id}–{start_id + total - 1}\n"
        f"Maximum per request: {MAX_FORWARD}",
    )
    start_phase(user_id, "forwarding")
    started = time.monotonic()
    success = failed = skipped = processed = 0
    try:
        # Resolve the peer after restart before making copy/forward requests.
        await client.get_chat(source_chat)
        for offset in range(0, total, BATCH_SIZE):
            if is_cancelled(user_id):
                raise asyncio.CancelledError()
            ids = list(range(start_id + offset, start_id + min(offset + BATCH_SIZE, total)))
            valid_ids = await _valid_message_ids(client, source_chat, ids)
            skipped += len(ids) - len(valid_ids)
            if with_citation:
                # Pyrogram accepts a list of message IDs for a single forward call.
                batch_success = await _forward_batch(client, destination, source_chat, valid_ids) if valid_ids else 0
                success += batch_success
                failed += len(valid_ids) - batch_success
                processed += len(ids)
            else:
                for message_id in valid_ids:
                    if is_cancelled(user_id):
                        raise asyncio.CancelledError()
                    if await _copy_one(client, destination, source_chat, message_id):
                        success += 1
                    else:
                        failed += 1
                    processed += 1
            if not with_citation:
                processed += len(ids) - len(valid_ids)
            await status.edit(_progress(processed, total, started, success, failed, skipped))

        elapsed = int(time.monotonic() - started)
        await status.edit(
            f"✅ **{'Forwarding' if with_citation else 'Copying'} completed**\n\n"
            f"Total checked: **{total}**\nSuccessful: **{success}**\n"
            f"Failed: **{failed}**\nSkipped (deleted/service): **{skipped}**\n"
            f"Time: **{elapsed}s**"
        )
    except asyncio.CancelledError:
        await status.edit(
            f"🛑 **Operation cancelled**\nProcessed: {processed}/{total}\n"
            f"Successful: {success} · Failed: {failed} · Skipped: {skipped}"
        )
    except Exception as exc:
        await status.edit(f"❌ Forwarding failed: `{str(exc)[:350]}`")
        raise
    finally:
        clear(user_id)


@app.on_message(filters.me & filters.command("ren", prefixes=P))
@command_status("Message copy", "📤 Copying Telegram messages")
async def cmd_rename_forward(client, msg: Message):
    await _run_forward(client, msg, with_citation=False)


@app.on_message(filters.me & filters.command("renfull", prefixes=P))
@command_status("Message forwarding", "📤 Forwarding Telegram messages")
async def cmd_forward_with_cite(client, msg: Message):
    await _run_forward(client, msg, with_citation=True)
