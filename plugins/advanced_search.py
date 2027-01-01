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


def _query_excerpt(text, query, max_length=120):
    """Return a short snippet centered on the searched phrase or a query word."""
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= max_length:
        return text

    folded = text.casefold()
    needle = query.casefold()
    position = folded.find(needle)

    if position < 0:
        # Multi-word searches often match individual terms rather than the
        # complete phrase. Anchor the snippet on the first matching term.
        terms = [term for term in re.findall(r"\w+", query) if len(term) > 1]
        positions = [folded.find(term.casefold()) for term in terms]
        positions = [pos for pos in positions if pos >= 0]
        position = min(positions) if positions else 0

    context = max_length // 2
    start = max(0, position - context)
    end = min(len(text), start + max_length)
    start = max(0, end - max_length)

    snippet = text[start:end]
    if start:
        snippet = "…" + snippet
    if end < len(text):
        snippet += "…"
    return snippet


def _format_result(message, query):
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
    else:
        body = _query_excerpt(body, query)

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

    await msg.edit("⌕ just.a.bot · Searching Telegram…")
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

        blocks = [_format_result(item, raw_query) for item in page_results]
        heading = (
            f"◈ <b>just.a.bot · SEARCH</b> · {len(results)} fetched"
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
            f"✕ Telegram search failed: {escape(str(exc)[:220])}"
        )
    except Exception as exc:
        await edit_and_schedule(
            msg,
            f"✕ Search failed ({type(exc).__name__}): {escape(str(exc)[:180])}"
        )
