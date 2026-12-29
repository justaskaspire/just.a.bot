"""Advanced Telegram search with bounded server-side search and optional local-index lookup.

Existing local-index data is read-only from this command.
"""
import asyncio
import re
import shlex
import sqlite3
from datetime import datetime, timezone
from html import escape
from pathlib import Path

from pyrogram import enums, filters, types
from pyrogram.errors import FloodWait, RPCError
from pyrogram.types import Message

from bot import app
from config import Config
from utils.message_cleanup import edit_and_schedule

P = Config.CMD_PREFIX
DB_PATH = Path("data/search_index.sqlite3")
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

PAGE_SIZE = 10
GLOBAL_DIALOG_LIMIT = 50
PER_CHAT_LIMIT = 8
INDEX_DEFAULT_LIMIT = 1000
INDEX_MAX_LIMIT = 5000

MEDIA_FILTERS = {
    "photo": "PHOTO",
    "video": "VIDEO",
    "document": "DOCUMENT",
    "file": "DOCUMENT",
    "audio": "AUDIO",
    "music": "AUDIO",
    "voice": "VOICE_NOTE",
    "video_note": "VIDEO_NOTE",
    "animation": "ANIMATION",
    "gif": "ANIMATION",
    "url": "URL",
}


def _connect():
    # A plain SQLite table keeps this lightweight on small hosting plans.
    db = sqlite3.connect(str(DB_PATH), timeout=15)
    db.row_factory = sqlite3.Row
    db.execute(
        """CREATE TABLE IF NOT EXISTS indexed_messages (
            chat_id INTEGER NOT NULL,
            message_id INTEGER NOT NULL,
            chat_title TEXT,
            sender_id INTEGER,
            sender_name TEXT,
            message_date TEXT,
            body TEXT NOT NULL,
            media_type TEXT,
            message_link TEXT,
            PRIMARY KEY (chat_id, message_id)
        )"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS indexed_chats (
            chat_id INTEGER PRIMARY KEY,
            chat_title TEXT,
            indexed_count INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT
        )"""
    )
    return db


def _media_type(message):
    for key in ("photo", "video", "document", "audio", "voice",
                "video_note", "animation", "sticker"):
        if getattr(message, key, None) is not None:
            return key
    return "text"


def _body(message):
    return (getattr(message, "text", None)
            or getattr(message, "caption", None)
            or "").strip()


def _sender(message):
    user = getattr(message, "from_user", None)
    if user:
        name = " ".join(x for x in (user.first_name, user.last_name) if x)
        return user.id, name or (f"@{user.username}" if user.username else "User")
    sender_chat = getattr(message, "sender_chat", None)
    if sender_chat:
        return sender_chat.id, sender_chat.title or "Channel"
    return None, "Unknown"


def _link(message):
    try:
        if message.link:
            return message.link
    except Exception:
        pass
    chat = getattr(message, "chat", None)
    username = getattr(chat, "username", None)
    if username:
        return f"https://t.me/{username}/{message.id}"
    return None


def _store_message(db, message):
    body = _body(message)
    if not body and _media_type(message) == "text":
        return False
    chat = message.chat
    sender_id, sender_name = _sender(message)
    date = message.date.astimezone(timezone.utc).isoformat() if message.date else ""
    db.execute(
        """INSERT INTO indexed_messages
           (chat_id, message_id, chat_title, sender_id, sender_name,
            message_date, body, media_type, message_link)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(chat_id, message_id) DO UPDATE SET
             chat_title=excluded.chat_title, sender_id=excluded.sender_id,
             sender_name=excluded.sender_name, message_date=excluded.message_date,
             body=excluded.body, media_type=excluded.media_type,
             message_link=excluded.message_link""",
        (chat.id, message.id, chat.title or chat.first_name or chat.username or "Saved Messages",
         sender_id, sender_name, date, body, _media_type(message), _link(message))
    )
    return True


def _parse_search(raw):
    try:
        tokens = shlex.split(raw)
    except ValueError as exc:
        raise ValueError(f"Invalid quotes: {exc}")
    query, opts = [], {}
    for token in tokens:
        if ":" in token:
            key, value = token.split(":", 1)
            if key.lower() in {"in", "from", "after", "before", "type", "page"}:
                opts[key.lower()] = value
                continue
        query.append(token)
    return " ".join(query).strip(), opts


def _parse_date(value, label):
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        # "before:YYYY-MM-DD" includes the full specified day.
        if label == "before":
            parsed = parsed.replace(hour=23, minute=59, second=59, microsecond=999999)
        return parsed
    except ValueError:
        raise ValueError(f"{label} must use YYYY-MM-DD.")


def _matches_date(message, after, before):
    if not after and not before:
        return True
    date = getattr(message, "date", None)
    if not date:
        return False
    date = date.replace(tzinfo=timezone.utc) if date.tzinfo is None else date.astimezone(timezone.utc)
    return (not after or date >= after) and (not before or date <= before)


def _format_result(message, indexed=False):
    chat = getattr(message, "chat", None)
    chat_name = (getattr(chat, "title", None) or getattr(chat, "first_name", None)
                 or getattr(chat, "username", None) or "Chat")
    sender_id, sender_name = _sender(message)
    body = _body(message) or f"[{_media_type(message)}]"
    body = re.sub(r"\s+", " ", body)
    if len(body) > 180:
        body = body[:177] + "..."
    date = message.date.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if message.date else "Unknown date"
    link = _link(message)
    lines = [
        f"<b>{escape(chat_name)}</b> · {escape(sender_name)}",
        f"<code>{date}</code> · ID <code>{message.id}</code>",
        escape(body),
    ]
    if link:
        lines.append(f'<a href="{escape(link, quote=True)}">Open message</a>')
    if indexed:
        lines.append("<i>Local index</i>")
    return "\n".join(lines)


async def _search_chat(client, chat_id, query, media_filter, from_user, after, before, limit):
    results = []
    # Date filters are applied client-side by Pyrogram's high-level method.
    # Scan a bounded 100-message window so recent non-matches do not hide
    # matching messages later in the chat history.
    scan_limit = min(100, max(limit, 100 if after or before else limit))
    kwargs = {"query": query, "limit": scan_limit}
    if media_filter is not None:
        kwargs["filter"] = media_filter
    if from_user:
        kwargs["from_user"] = from_user
    async for found in client.search_messages(chat_id, **kwargs):
        if _matches_date(found, after, before):
            results.append(found)
            if len(results) >= limit:
                break
    return results


def _indexed_search(query, chat_id=None, media_type=None, after=None, before=None, limit=PAGE_SIZE):
    db = _connect()
    try:
        where, params = [], []
        if chat_id is not None:
            where.append("chat_id=?")
            params.append(chat_id)
        if media_type:
            where.append("media_type=?")
            params.append(media_type)
        if after:
            where.append("message_date>=?")
            params.append(after.isoformat())
        if before:
            where.append("message_date<=?")
            params.append(before.isoformat())
        if query:
            # Literal substring matching; user-provided % and _ are not wildcards.
            where.append("instr(lower(body), lower(?)) > 0")
            params.append(query)
        sql = "SELECT * FROM indexed_messages"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY message_date DESC LIMIT ?"
        params.append(limit)
        return [dict(row) for row in db.execute(sql, params).fetchall()]
    finally:
        db.close()


def _indexed_render(row):
    body = re.sub(r"\s+", " ", row["body"] or "") or f"[{row['media_type']}]"
    if len(body) > 180:
        body = body[:177] + "..."
    lines = [
        f"<b>{escape(row['chat_title'] or 'Chat')}</b> · {escape(row['sender_name'] or 'Unknown')}",
        f"<code>{escape(row['message_date'] or 'Unknown date')}</code> · ID <code>{row['message_id']}</code>",
        escape(body),
    ]
    if row["message_link"]:
        lines.append(f'<a href="{escape(row["message_link"], quote=True)}">Open message</a>')
    lines.append("<i>Local index</i>")
    return "\n".join(lines)


@app.on_message(filters.me & filters.command("find", prefixes=P))
async def cmd_search(client, msg: Message):
    raw = (msg.text or "").split(None, 1)
    if len(raw) < 2:
        await edit_and_schedule(msg,
            f"<b>Advanced Search</b>\n"
            f"<code>{P}find words in:@chat from:@user after:2026-01-01</code>\n"
            f"<code>{P}find type:video tutorial</code>\n"
            "Search Telegram messages with optional filters."
        )
        return
    try:
        query, opts = _parse_search(raw[1])
        after = _parse_date(opts["after"], "after") if opts.get("after") else None
        before = _parse_date(opts["before"], "before") if opts.get("before") else None
        if after and before and after > before:
            raise ValueError("'after' cannot be later than 'before'.")
        page = max(1, int(opts.get("page", "1")))
        media_name = opts.get("type")
        if media_name and media_name.lower() not in MEDIA_FILTERS:
            raise ValueError("Unsupported type. Use photo, video, document, audio, voice, animation or url.")
        if not query and not media_name:
            raise ValueError("Enter search words or a type: filter.")
        if len(query) > 200:
            raise ValueError("Search query is too long (maximum 200 characters).")
        media_filter = None
        if media_name:
            enum_name = MEDIA_FILTERS[media_name.lower()]
            media_filter = getattr(enums.MessagesFilter, enum_name, None)
            if media_filter is None:
                raise ValueError(f"This Pyrogram build does not support the '{media_name}' filter.")
        target_value = opts.get("in")
        if target_value and target_value.lower().replace("_", " ") in {"saved", "saved messages", "me", "self"}:
            target_value = "me"
        target_chat = await client.get_chat(target_value) if target_value else None
        from_user = opts.get("from")
        await edit_and_schedule(msg,"🔎 Searching Telegram…")
        found = []
        indexed = []
        if target_chat:
            found = await _search_chat(client, target_chat.id, query, media_filter, from_user, after, before, PAGE_SIZE * page)
        else:
            # Global search is performed as bounded per-dialog searches to avoid
            # relying on non-portable raw searchGlobal methods.
            dialogs_seen = 0
            async for dialog in client.get_dialogs(limit=GLOBAL_DIALOG_LIMIT):
                dialogs_seen += 1
                try:
                    batch = await _search_chat(client, dialog.chat.id, query, media_filter, from_user, after, before, PER_CHAT_LIMIT)
                    found.extend(batch)
                except FloodWait:
                    raise
                except (RPCError, ValueError, TypeError):
                    continue
                if len(found) >= PAGE_SIZE * page:
                    break
                await asyncio.sleep(0.08)
        # Local index supplements Telegram's live results; it never indexes automatically.
        indexed_media_type = None
        if media_name:
            indexed_media_type = {
                "file": "document", "gif": "animation", "music": "audio"
            }.get(media_name.lower(), media_name.lower())
        # Do not merge local results when a sender or URL filter is requested:
        # the compact index does not retain all Telegram sender/link entities.
        rows = [] if (from_user or indexed_media_type == "url") else _indexed_search(
            query, target_chat.id if target_chat else None,
            indexed_media_type, after, before, limit=PAGE_SIZE * page
        )
        seen = set()
        merged = []
        for item in found:
            key = (item.chat.id, item.id)
            if key not in seen:
                seen.add(key)
                merged.append(("live", item))
        for row in rows:
            key = (row["chat_id"], row["message_id"])
            if key not in seen:
                seen.add(key)
                merged.append(("indexed", row))
        start = (page - 1) * PAGE_SIZE
        def _result_date(item):
            kind, value = item
            raw_date = value.date if kind == "live" else value.get("message_date")
            if not raw_date:
                return ""
            return raw_date.isoformat() if hasattr(raw_date, "isoformat") else str(raw_date)

        merged.sort(key=_result_date, reverse=True)
        page_items = merged[start:start + PAGE_SIZE]
        if not page_items:
            await edit_and_schedule(msg,"No matching messages found. Try a shorter query or another filter.")
            return
        blocks = []
        for kind, item in page_items:
            blocks.append(_format_result(item) if kind == "live" else _indexed_render(item))
        title = f"<b>SEARCH RESULTS</b> · {len(merged)} collected · page {page}"
        if not target_chat:
            title += f"\n<i>Global scan: up to {GLOBAL_DIALOG_LIMIT} recent dialogs</i>"
        title += "\n\n"
        next_query = re.sub(r"(?<!\S)page:\d+(?!\S)", "", raw[1]).strip()
        footer = f"\n\nUse <code>{P}find page:{page + 1} {escape(next_query)}</code> for next page."
        await edit_and_schedule(msg,title + "\n\n".join(blocks) + footer,
                       link_preview_options=types.LinkPreviewOptions(is_disabled=True))
    except ValueError as exc:
        await edit_and_schedule(msg,f"❌ {escape(str(exc))}")
    except RPCError as exc:
        await edit_and_schedule(msg,f"❌ Telegram search failed: {escape(str(exc)[:220])}")
    except Exception as exc:
        await edit_and_schedule(msg,f"❌ Search failed ({type(exc).__name__}): {escape(str(exc)[:180])}")

