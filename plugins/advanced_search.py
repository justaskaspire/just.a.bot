"""Simple global Telegram message search for the logged-in account."""

import re
from html import escape

from pyrogram import filters
from pyrogram.errors import RPCError
from pyrogram.types import Message
from pyrogram.raw import functions, types
from datetime import datetime, timezone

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

        blocks = [_format_result(item, raw_query) for item in page_results]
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


def _raw_public_result(message, chats, query):
    peer = getattr(message, "peer_id", None)
    channel_id = getattr(peer, "channel_id", None)
    chat = next(
        (item for item in chats if getattr(item, "id", None) == channel_id),
        None
    )
    title = getattr(chat, "title", None) or "Public channel"
    username = getattr(chat, "username", None)
    text = (getattr(message, "message", None) or "").strip()
    excerpt = _query_excerpt(text, query) if text else "[media post]"
    date_value = getattr(message, "date", None)
    if isinstance(date_value, int):
        date_value = datetime.fromtimestamp(date_value, tz=timezone.utc)
    date = date_value.strftime("%Y-%m-%d %H:%M UTC") if date_value else "Unknown date"

    lines = [
        f"<b>{escape(title)}</b>",
        f"<code>{escape(date)}</code> · ID <code>{getattr(message, 'id', 0)}</code>",
        escape(excerpt),
    ]
    if username and getattr(message, "id", None):
        link = f"https://t.me/{username}/{message.id}"
        lines.append(f'<a href="{escape(link, quote=True)}">Open post</a>')
    elif getattr(message, "id", None):
        lines.append(f'<a href="https://t.me/c/{channel_id}/{message.id}">Open post</a>')
    return "\n".join(lines)


@app.on_message(filters.me & filters.command("public", prefixes=P))
async def cmd_public_search(client, msg: Message):
    parts = (msg.text or "").split(None, 1)
    if len(parts) < 2 or not parts[1].strip():
        await edit_and_schedule(
            msg,
            f"<b>Global Public Channel Search</b>\n"
            f"Usage: <code>{P}public search words</code>\n"
            f"Hashtags: <code>{P}public #python</code>\n"
            "Searches posts from public channels, including channels you haven't joined."
        )
        return

    raw_query = parts[1].strip()
    if len(raw_query) > 200:
        await edit_and_schedule(msg, "Search query is too long. Maximum: 200 characters.")
        return

    is_hashtag = raw_query.startswith("#") and len(raw_query) > 1 and not any(
        char.isspace() for char in raw_query
    )
    hashtag = raw_query[1:] if is_hashtag else None
    query = None if is_hashtag else raw_query

    await msg.edit("🌍 Searching public Telegram channels…")
    try:
        free_status = None
        if query:
            # Check the free allowance before every full-text public search.
            # Never pass allow_paid_stars, so this command cannot spend Stars.
            free_status = await client.invoke(
                functions.channels.CheckSearchPostsFlood(query=query)
            )
            remains = getattr(free_status, "remains", None)
            query_is_free = getattr(free_status, "query_is_free", False)
            if not query_is_free and (remains is None or remains <= 0):
                wait_till = getattr(free_status, "wait_till", None)
                wait_text = ""
                if wait_till:
                    reset = datetime.fromtimestamp(wait_till, tz=timezone.utc)
                    wait_text = f"\nFree search allowance resets around: <code>{escape(reset.strftime('%Y-%m-%d %H:%M UTC'))}</code>"
                await edit_and_schedule(
                    msg,
                    "⛔ Telegram reports no free global public-search slots for this query."
                    "\nNo Stars were spent. Try again after the allowance resets, or search a hashtag."
                    + wait_text
                )
                return

        result = await client.invoke(
            functions.channels.SearchPosts(
                hashtag=hashtag,
                query=query,
                offset_rate=0,
                offset_peer=types.InputPeerEmpty(),
                offset_id=0,
                limit=10
            )
        )
        messages = getattr(result, "messages", []) or []
        chats = getattr(result, "chats", []) or []
        if not messages:
            await edit_and_schedule(msg, "No public channel posts found.")
            return

        blocks = [_raw_public_result(item, chats, raw_query) for item in messages[:10]]
        count = getattr(result, "count", len(messages))
        heading = (
            f"<b>PUBLIC CHANNEL SEARCH</b> · {count} results\n"
            f"<code>{escape(raw_query)}</code>\n\n"
        )
        footer = ""
        if query and free_status is not None:
            remains = getattr(free_status, "remains", None)
            if remains is not None:
                footer = f"\n\nFree searches remaining before this search: <code>{remains}</code>"
        await edit_and_schedule(msg, heading + "\n\n".join(blocks) + footer)
    except RPCError as exc:
        await edit_and_schedule(
            msg,
            f"❌ Telegram public search failed: {escape(str(exc)[:220])}"
        )
    except Exception as exc:
        await edit_and_schedule(
            msg,
            f"❌ Public search failed ({type(exc).__name__}): {escape(str(exc)[:180])}"
        )
