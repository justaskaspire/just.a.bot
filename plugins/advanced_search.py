"""Simple global Telegram message search for the logged-in account."""

import re
from html import escape

from pyrogram import filters
from pyrogram.errors import RPCError
from pyrogram.types import Message

from bot import app
from config import Config
from utils.message_cleanup import edit_and_schedule

P = Config.CMD_PREFIX
PAGE_SIZE = 10
MAX_PAGE = 100


def _message_text(message):
    return (getattr(message, "text", None)
            or getattr(message, "caption", None)
            or "").strip()


def _chat_name(message):
    chat = getattr(message, "chat", None)
    return (
        getattr(chat, "title", None)
        or getattr(chat, "first_name", None)
        or getattr(chat, "username", None)
        or "Telegram chat"
    )


def _sender_name(message):
    user = getattr(message, "from_user", None)
    if user:
        name = " ".join(part for part in (user.first_name, user.last_name) if part)
        return name or (f"@{user.username}" if user.username else str(user.id))
    sender_chat = getattr(message, "sender_chat", None)
    if sender_chat:
        return sender_chat.title or "Channel"
    return "Unknown sender"


def _message_link(message):
    try:
        return message.link
    except Exception:
        return None


def _format_result(message):
    body = _message_text(message)
    if not body:
        media = next(
            (name for name in (
                "photo", "video", "document", "audio",
                "voice", "video_note", "animation", "sticker"
            ) if getattr(message, name, None) is not None),
            "message"
        )
        body = f"[{media}]"

    body = re.sub(r"\\s+", " ", body)
    if len(body) > 220:
        body = body[:217] + "..."

    date = message.date.strftime("%Y-%m-%d %H:%M UTC") if message.date else "Unknown date"
    lines = [
        f"<b>{escape(_chat_name(message))}</b> · {escape(_sender_name(message))}",
        f"<code>{escape(date)}</code> · ID <code>{message.id}</code>",
        escape(body),
    ]

    link = _message_link(message)
    if link:
        lines.append(f'<a href="{escape(link, quote=True)}">Open message</a>')
    return "\n".join(lines)


@app.on_message(filters.me & filters.command("find", prefixes=P))
async def cmd_search(client, msg: Message):
    parts = (msg.text or "").split(None, 1)
    if len(parts) < 2 or not parts[1].strip():
        await edit_and_schedule(
            msg,
            f"<b>Global Telegram Search</b>\n"
            f"Usage: <code>{P}find search words</code>\n"
            "Searches messages across your Telegram chats, groups and channels."
        )
        return

    raw_query = parts[1].strip()
    page = 1
    match = re.search(r"(?:^|\\s)page:(\\d+)(?:\\s|$)", raw_query)
    if match:
        page = int(match.group(1))
        raw_query = (raw_query[:match.start()] + " " + raw_query[match.end():]).strip()

    if not raw_query:
        await edit_and_schedule(msg, "Enter words to search for.")
        return
    if len(raw_query) > 200:
        await edit_and_schedule(msg, "Search query is too long. Maximum: 200 characters.")
        return
    if page < 1 or page > MAX_PAGE:
        await edit_and_schedule(msg, f"Page must be between 1 and {MAX_PAGE}.")
        return

    await msg.edit("🔎 Searching all Telegram chats…")
    try:
        # Telegram performs the global search server-side. This is not a
        # loop over recent dialogs or a local message-history scan.
        results = []
        async for found in client.search_global(
            query=raw_query,
            limit=PAGE_SIZE * page + 1
        ):
            results.append(found)

        start = (page - 1) * PAGE_SIZE
        page_results = results[start:start + PAGE_SIZE]
        if not page_results:
            await edit_and_schedule(msg, "No matching messages found.")
            return

        blocks = [_format_result(item) for item in page_results]
        heading = (
            f"<b>GLOBAL SEARCH</b> · {len(results)} fetched"
            f" · page {page}\n"
            f"<code>{escape(raw_query)}</code>\n\n"
        )
        footer = ""
        if len(results) > start + PAGE_SIZE and page < MAX_PAGE:
            footer = (
                f"\n\nNext page: "
                f"<code>{P}find {escape(raw_query)} page:{page + 1}</code>"
            )

        await edit_and_schedule(
            msg,
            heading + "\n\n".join(blocks) + footer
        )
    except RPCError as exc:
        await edit_and_schedule(
            msg,
            f"❌ Telegram search failed: {escape(str(exc)[:220])}"
        )
    except Exception as exc:
        await edit_and_schedule(
            msg,
            f"❌ Search failed ({type(exc).__name__}): {escape(str(exc)[:180])}"
        )
