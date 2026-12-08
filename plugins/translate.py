"""Online message translation using Google's lightweight web translation endpoint.

No local models, language packs, or additional Python dependencies are used.
The endpoint is unofficial and may change or be rate-limited by Google.
"""
import asyncio
import html

import aiohttp
from pyrogram import filters
from pyrogram.types import Message

from bot import app
from config import Config

P = Config.CMD_PREFIX
TRANSLATE_URL = "https://translate.googleapis.com/translate_a/single"
MAX_INPUT_CHARS = 4500
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=25)


async def _translate_text(text: str, target: str) -> tuple[str, str | None]:
    params = {
        "client": "gtx",
        "sl": "auto",
        "tl": target,
        "dt": "t",
        "q": text,
    }
    headers = {"User-Agent": "Mozilla/5.0"}
    async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT, headers=headers) as session:
        async with session.get(TRANSLATE_URL, params=params) as response:
            if response.status == 429:
                raise RuntimeError("Translation service rate limit reached. Try again later.")
            if response.status != 200:
                raise RuntimeError(f"Translation service returned HTTP {response.status}.")
            payload = await response.json(content_type=None)

    if not isinstance(payload, list) or not payload or not isinstance(payload[0], list):
        raise RuntimeError("The translation service returned an unexpected response.")

    translated = []
    for segment in payload[0]:
        if isinstance(segment, list) and segment and isinstance(segment[0], str):
            translated.append(segment[0])

    result = "".join(translated).strip()
    if not result:
        raise RuntimeError("The service did not return a translation.")

    detected = payload[2] if len(payload) > 2 and isinstance(payload[2], str) else None
    return result, detected


@app.on_message(filters.me & filters.command("translate", prefixes=P))
async def cmd_translate(_, msg: Message):
    args = (msg.text or "").split()
    target = "en"
    if len(args) > 1:
        if args[1].lower() == "ru":
            target = "ru"
        else:
            await msg.edit(f"Usage: {P}translate [ru] — reply to a message.")
            return

    replied = msg.reply_to_message
    if not replied:
        await msg.edit(f"Reply to a text message and use {P}translate. Add 'ru' for Russian.")
        return

    source_text = replied.text or replied.caption
    if not source_text or not source_text.strip():
        await msg.edit("❌ The replied message has no translatable text.")
        return

    source_text = source_text.strip()
    if len(source_text) > MAX_INPUT_CHARS:
        await msg.edit(
            f"❌ Message is too long ({len(source_text)} characters). "
            f"Current limit: {MAX_INPUT_CHARS} characters."
        )
        return

    await msg.edit("🌐 Translating online...")
    try:
        translated, detected = await _translate_text(source_text, target)
        language_note = f"\n\nDetected: <code>{html.escape(detected)}</code>" if detected else ""
        heading = "🇷🇺 Russian translation" if target == "ru" else "🇬🇧 English translation"
        safe_translation = html.escape(translated)
        output = f"<b>{heading}</b>{language_note}\n\n{safe_translation}"
        if len(output) > 4096:
            shortened = translated
            while len(html.escape(shortened)) > 3800:
                shortened = shortened[: max(1, int(len(shortened) * 0.8))]
            safe_translation = html.escape(shortened)
            output = (
                f"<b>{heading}</b>{language_note}\n\n{safe_translation}"
                "\n\n<i>Translation shortened to fit Telegram.</i>"
            )
        await msg.edit(output, parse_mode="html", disable_web_page_preview=True)
    except (aiohttp.ClientError, asyncio.TimeoutError):
        await msg.edit("❌ Could not reach the online translation service. Check the connection and try again.")
    except Exception as exc:
        await msg.edit(f"❌ Translation failed: {str(exc)[:250]}")
