import asyncio
import base64
import mimetypes
import os
import tempfile

import aiohttp

from pyrogram import filters
from pyrogram.enums import ChatAction
from pyrogram.types import Message

from bot import app
from config import Config

P = Config.CMD_PREFIX
API_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    f"{Config.GEMINI_MODEL}:generateContent"
)
SYSTEM_PROMPT = (
    "You are JustaBot AI, a helpful and accurate assistant. "
    "Answer clearly and naturally. Use the language of the user's message. "
    "If you are unsure, say so instead of inventing facts. "
    "When media is provided, base your answer on the actual media content."
)
MAX_TELEGRAM_TEXT = 3900
# Keep the encoded request comfortably below the legacy Gemini inline-data limit.
MAX_MEDIA_BYTES = 14 * 1024 * 1024

SUPPORTED_MIME_PREFIXES = ("image/", "audio/", "video/")
SUPPORTED_DOCUMENT_MIMES = {
    "application/pdf",
    "text/plain",
    "text/csv",
}


def _split_text(text, limit=MAX_TELEGRAM_TEXT):
    """Split long AI output into Telegram-safe chunks without dropping text."""
    chunks = []
    remaining = text.strip()
    while len(remaining) > limit:
        split_at = remaining.rfind("\n", 0, limit)
        if split_at < limit // 2:
            split_at = remaining.rfind(" ", 0, limit)
        if split_at < limit // 2:
            split_at = limit
        chunks.append(remaining[:split_at].strip())
        remaining = remaining[split_at:].strip()
    if remaining:
        chunks.append(remaining)
    return chunks


async def _typing_loop(client, chat_id):
    try:
        while True:
            await client.send_chat_action(chat_id, ChatAction.TYPING)
            await asyncio.sleep(4)
    except asyncio.CancelledError:
        raise
    except Exception:
        pass


def _media_details(message):
    """Return (media kind, MIME type, safe extension) for supported Telegram media."""
    if message.photo:
        return "photo", "image/jpeg", ".jpg"

    if message.video:
        mime = message.video.mime_type or "video/mp4"
        return "video", mime, ".mp4"

    if message.animation:
        return "video", "video/mp4", ".mp4"

    if message.video_note:
        return "video", "video/mp4", ".mp4"

    if message.voice:
        return "audio", message.voice.mime_type or "audio/ogg", ".ogg"

    if message.audio:
        mime = message.audio.mime_type or "audio/mpeg"
        ext = mimetypes.guess_extension(mime) or ".audio"
        return "audio", mime, ext

    if message.document:
        mime = message.document.mime_type or "application/octet-stream"
        if mime.startswith(SUPPORTED_MIME_PREFIXES):
            kind = mime.split("/", 1)[0]
            ext = os.path.splitext(message.document.file_name or "")[1]
            return kind, mime, ext or (mimetypes.guess_extension(mime) or ".bin")
        if mime in SUPPORTED_DOCUMENT_MIMES:
            ext = os.path.splitext(message.document.file_name or "")[1]
            return "document", mime, ext or mimetypes.guess_extension(mime) or ".dat"

    return None


def _message_prompt(message):
    return (message.text or message.caption or "").strip()


async def _download_media(client, media_message, destination):
    path = await client.download_media(media_message, file_name=destination)
    if not path or not os.path.isfile(path):
        raise RuntimeError("Telegram did not provide a downloadable media file.")
    size = os.path.getsize(path)
    if size <= 0:
        raise RuntimeError("The downloaded media file is empty.")
    if size > MAX_MEDIA_BYTES:
        raise ValueError(
            f"Media is {size / (1024 * 1024):.1f} MB. "
            f"The current .ai inline upload limit is {MAX_MEDIA_BYTES / (1024 * 1024):.0f} MB."
        )
    return path


async def _request_gemini(session, headers, payload):
    async with session.post(API_URL, headers=headers, json=payload) as response:
        try:
            data = await response.json(content_type=None)
        except Exception:
            data = {}

        if response.status in (401, 403):
            error = data.get("error", {}).get("message", "")
            raise RuntimeError(
                "Google rejected the API key or model access. " + error[:350]
            )
        if response.status == 429:
            error = data.get("error", {}).get("message", "")
            raise RuntimeError("Gemini rate limit or quota reached. " + error[:300])
        if response.status >= 400:
            error = data.get("error", {}).get("message", "")
            raise RuntimeError(
                f"Gemini API request failed (HTTP {response.status}). {error[:400]}"
            )
        return data


@app.on_message(filters.me & filters.command("ai", prefixes=P))
async def cmd_ai(client, msg: Message):
    command_text = _message_prompt(msg)
    parts = command_text.split(maxsplit=1)
    prompt = parts[1].strip() if len(parts) > 1 else ""

    # A command can analyze media attached to itself, or media/text it replies to.
    media_message = msg if _media_details(msg) else None
    replied = msg.reply_to_message
    if media_message is None and replied:
        media_message = replied if _media_details(replied) else None

    if not prompt and replied and media_message is None:
        prompt = _message_prompt(replied)

    media_info = _media_details(media_message) if media_message else None

    if not prompt and not media_info:
        await msg.edit(
            f"🤖 <b>JustaBot AI</b>\n\n"
            f"Usage: <code>{P}ai your question</code>\n"
            f"Or reply to text, a photo, video, voice message, audio or supported document "
            f"with <code>{P}ai</code>."
        )
        return

    if not Config.GEMINI_API_KEY:
        await msg.edit(
            "⚙️ <b>AI is not configured yet.</b>\n"
            "Set <code>GEMINI_API_KEY</code> in the hosting environment."
        )
        return

    if media_info and not prompt:
        kind = media_info[0]
        prompt = {
            "photo": "Describe this image and identify its important details.",
            "video": "Describe this video, including the main events and relevant details.",
            "audio": "Understand this audio. Transcribe speech when present and summarize its content.",
            "document": "Read and summarize this document. Highlight its important information.",
        }.get(kind, "Analyze the attached media.")

    await msg.edit("🤖 Analyzing..." if media_info else "🤖 Thinking...")
    typing_task = asyncio.create_task(_typing_loop(client, msg.chat.id))
    timeout = aiohttp.ClientTimeout(total=150, connect=20)
    headers = {
        "x-goog-api-key": Config.GEMINI_API_KEY,
        "Content-Type": "application/json",
    }

    try:
        user_parts = []

        if media_info:
            kind, mime_type, extension = media_info
            if not (
                mime_type.startswith(SUPPORTED_MIME_PREFIXES)
                or mime_type in SUPPORTED_DOCUMENT_MIMES
            ):
                await msg.edit(
                    f"❌ This document format is not supported by .ai yet.\n"
                    f"Detected type: <code>{mime_type}</code>"
                )
                return

            with tempfile.TemporaryDirectory(prefix="justabot_ai_") as temp_dir:
                target = os.path.join(temp_dir, "media" + extension)
                try:
                    media_path = await _download_media(client, media_message, target)
                except ValueError as exc:
                    await msg.edit(f"❌ {exc}")
                    return

                with open(media_path, "rb") as media_file:
                    encoded = base64.b64encode(media_file.read()).decode("ascii")

                user_parts.append({
                    "inlineData": {
                        "mimeType": mime_type,
                        "data": encoded,
                    }
                })
                user_parts.append({"text": prompt})

                payload = {
                    "systemInstruction": {
                        "parts": [{"text": SYSTEM_PROMPT}]
                    },
                    "contents": [{"role": "user", "parts": user_parts}],
                    "generationConfig": {"maxOutputTokens": 900},
                }

                async with aiohttp.ClientSession(timeout=timeout) as session:
                    data = await _request_gemini(session, headers, payload)
        else:
            payload = {
                "systemInstruction": {
                    "parts": [{"text": SYSTEM_PROMPT}]
                },
                "contents": [
                    {"role": "user", "parts": [{"text": prompt}]}
                ],
                "generationConfig": {"maxOutputTokens": 900},
            }
            async with aiohttp.ClientSession(timeout=timeout) as session:
                data = await _request_gemini(session, headers, payload)

        candidates = data.get("candidates") or []
        parts_out = (
            (candidates[0].get("content") or {}).get("parts") or []
        ) if candidates else []
        answer = "".join(
            part.get("text", "")
            for part in parts_out
            if isinstance(part, dict)
        ).strip()

        if not answer:
            feedback = (
                candidates[0].get("finishReason", "")
                if candidates else ""
            )
            await msg.edit(
                "❌ Gemini returned no text. "
                f"Finish reason: <code>{str(feedback)[:100] or 'unknown'}</code>"
            )
            return

        chunks = _split_text(answer)
        await msg.edit(
            chunks[0],
            parse_mode=None,
            disable_web_page_preview=True,
        )
        for chunk in chunks[1:]:
            await client.send_message(
                msg.chat.id,
                chunk,
                reply_to_message_id=msg.id,
                parse_mode=None,
                disable_web_page_preview=True,
            )

    except asyncio.TimeoutError:
        await msg.edit("⌛ Gemini request timed out. Please try again.")
    except aiohttp.ClientError:
        await msg.edit("❌ Could not connect to Google Gemini. Check the hosting network.")
    except RuntimeError as exc:
        await msg.edit(f"❌ {str(exc)[:900]}")
    except Exception as exc:
        print(f"[AI] Unexpected error: {type(exc).__name__}: {exc}", flush=True)
        try:
            await msg.edit("❌ An unexpected error occurred while processing the AI request.")
        except Exception:
            pass
    finally:
        typing_task.cancel()
        try:
            await typing_task
        except asyncio.CancelledError:
            pass
