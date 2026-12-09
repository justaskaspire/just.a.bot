import asyncio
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
    "If you are unsure, say so instead of inventing facts."
)
MAX_TELEGRAM_TEXT = 3900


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
        # Typing indicators are cosmetic; they must not interrupt the request.
        pass


@app.on_message(filters.me & filters.command("ai", prefixes=P))
async def cmd_ai(client, msg: Message):
    parts = (msg.text or "").split(maxsplit=1)
    prompt = parts[1].strip() if len(parts) > 1 else ""

    if not prompt and msg.reply_to_message:
        replied = msg.reply_to_message
        prompt = (replied.text or replied.caption or "").strip()

    if not prompt:
        await msg.edit(
            f"🤖 <b>JustaBot AI</b>\n\n"
            f"Usage: <code>{P}ai your question</code>\n"
            f"Or reply to a text message with <code>{P}ai</code>."
        )
        return

    if not Config.GEMINI_API_KEY:
        await msg.edit(
            "⚙️ <b>AI is not configured yet.</b>\n"
            "Set <code>GEMINI_API_KEY</code> in the hosting environment."
        )
        return

    await msg.edit("🤖 Thinking...")
    typing_task = asyncio.create_task(_typing_loop(client, msg.chat.id))
    timeout = aiohttp.ClientTimeout(total=75, connect=15)
    headers = {
        "x-goog-api-key": Config.GEMINI_API_KEY,
        "Content-Type": "application/json",
    }
    payload = {
        "systemInstruction": {
            "parts": [{"text": SYSTEM_PROMPT}]
        },
        "contents": [
            {"role": "user", "parts": [{"text": prompt}]}
        ],
        "generationConfig": {
            "maxOutputTokens": 900
        },
    }

    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(API_URL, headers=headers, json=payload) as response:
                try:
                    data = await response.json(content_type=None)
                except Exception:
                    data = {}

                if response.status in (401, 403):
                    error = data.get("error", {}).get("message", "")
                    await msg.edit(
                        "❌ Google rejected the API key or access to this model. "
                        f"{error[:350]}"
                    )
                    return
                if response.status == 429:
                    error = data.get("error", {}).get("message", "")
                    await msg.edit(
                        "⏳ Gemini rate limit or quota reached. Try again later. "
                        f"{error[:300]}"
                    )
                    return
                if response.status >= 400:
                    error = data.get("error", {}).get("message", "")
                    await msg.edit(
                        f"❌ Gemini API request failed "
                        f"(<code>HTTP {response.status}</code>). {error[:500]}"
                    )
                    return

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
