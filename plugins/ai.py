import asyncio
import aiohttp

from pyrogram import filters
from pyrogram.enums import ChatAction
from pyrogram.types import Message

from bot import app
from config import Config

P = Config.CMD_PREFIX
API_URL = (
    f"https://api.cloudflare.com/client/v4/accounts/"
    f"{Config.CLOUDFLARE_ACCOUNT_ID}/ai/v1/chat/completions"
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

    if not Config.CLOUDFLARE_ACCOUNT_ID or not Config.CLOUDFLARE_API_TOKEN:
        await msg.edit(
            "⚙️ <b>AI is not configured yet.</b>\n"
            "Set <code>CLOUDFLARE_ACCOUNT_ID</code> and "
            "<code>CLOUDFLARE_API_TOKEN</code> in the hosting environment."
        )
        return

    await msg.edit("🤖 Thinking...")
    typing_task = asyncio.create_task(_typing_loop(client, msg.chat.id))
    timeout = aiohttp.ClientTimeout(total=75, connect=15)
    headers = {
        "Authorization": f"Bearer {Config.CLOUDFLARE_API_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": Config.CLOUDFLARE_AI_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": 900,
        "temperature": 0.6,
        "stream": False,
    }

    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(API_URL, headers=headers, json=payload) as response:
                try:
                    data = await response.json(content_type=None)
                except Exception:
                    data = {}

                if response.status == 401 or response.status == 403:
                    await msg.edit(
                        "❌ Cloudflare rejected the credentials. Check the Account ID "
                        "and make sure the API token has Workers AI permissions."
                    )
                    return
                if response.status == 429:
                    await msg.edit(
                        "⏳ Cloudflare AI rate limit or daily free allowance reached. "
                        "Please try again later."
                    )
                    return
                if response.status >= 400:
                    errors = data.get("errors") or []
                    detail = errors[0].get("message", "") if errors else ""
                    await msg.edit(
                        "❌ Cloudflare AI request failed "
                        f"(<code>HTTP {response.status}</code>). "
                        f"{detail[:500]}"
                    )
                    return

        choices = data.get("choices") or []
        answer = ""
        if choices:
            answer = (choices[0].get("message") or {}).get("content") or ""
        if isinstance(answer, list):
            answer = "".join(
                item.get("text", "") if isinstance(item, dict) else str(item)
                for item in answer
            )
        answer = str(answer).strip()

        if not answer:
            await msg.edit("❌ The AI service returned an empty response. Try again.")
            return

        chunks = _split_text(answer)
        await msg.edit(chunks[0], parse_mode=None, disable_web_page_preview=True)
        for chunk in chunks[1:]:
            await client.send_message(
                msg.chat.id,
                chunk,
                reply_to_message_id=msg.id,
                parse_mode=None,
                disable_web_page_preview=True,
            )

    except asyncio.TimeoutError:
        await msg.edit("⌛ AI request timed out. Please try again.")
    except aiohttp.ClientError:
        await msg.edit("❌ Could not connect to Cloudflare AI. Check the hosting network.")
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
