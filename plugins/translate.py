"""Online message translation through community LibreTranslate mirrors.

Uses only aiohttp (already required by the bot). No local models or language
packs are downloaded. Public community mirrors are independently operated and
may be unavailable, rate-limited, or change their policies.
"""
import asyncio
import html
import os

import aiohttp
from pyrogram import filters
from pyrogram.types import Message

from bot import app
from config import Config

P = Config.CMD_PREFIX
DEFAULT_ENDPOINTS = (
    "https://translate.cutie.dating",
    "https://translate.fedilab.app",
)
# Optional comma-separated override, e.g. LIBRETRANSLATE_URLS=https://host1,https://host2
TRANSLATE_ENDPOINTS = tuple(
    endpoint.strip().rstrip("/")
    for endpoint in os.getenv("LIBRETRANSLATE_URLS", "").split(",")
    if endpoint.strip()
) or DEFAULT_ENDPOINTS
MAX_INPUT_CHARS = 4500
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=18, connect=7)


class TranslationError(RuntimeError):
    """All configured translation mirrors failed."""


async def _translate_text(text: str, target: str) -> tuple[str, str | None, str]:
    payload = {"q": text, "source": "auto", "target": target, "format": "text"}
    failures = []

    async with aiohttp.ClientSession(
        timeout=REQUEST_TIMEOUT,
        headers={"Accept": "application/json", "Content-Type": "application/json"},
    ) as session:
        for endpoint in TRANSLATE_ENDPOINTS:
            try:
                async with session.post(f"{endpoint}/translate", json=payload) as response:
                    if response.status == 429:
                        failures.append(f"{endpoint}: rate limited (HTTP 429)")
                        continue
                    if response.status in (401, 403):
                        failures.append(f"{endpoint}: access denied (HTTP {response.status})")
                        continue
                    if response.status >= 500:
                        failures.append(f"{endpoint}: server error (HTTP {response.status})")
                        continue
                    if response.status != 200:
                        body = (await response.text())[:160]
                        failures.append(f"{endpoint}: HTTP {response.status}: {body}")
                        continue

                    try:
                        data = await response.json(content_type=None)
                    except (ValueError, aiohttp.ContentTypeError):
                        failures.append(f"{endpoint}: invalid JSON response")
                        continue

                    if not isinstance(data, dict):
                        failures.append(f"{endpoint}: unexpected response format")
                        continue
                    translated = data.get("translatedText")
                    if not isinstance(translated, str) or not translated.strip():
                        error = data.get("error")
                        failures.append(f"{endpoint}: {str(error or 'empty translation')[:120]}")
                        continue

                    detected_data = data.get("detectedLanguage") or {}
                    detected = (
                        detected_data.get("language")
                        if isinstance(detected_data, dict)
                        else None
                    )
                    return translated.strip(), detected, endpoint

            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                failures.append(f"{endpoint}: {type(exc).__name__}")

    details = "; ".join(failures)
    raise TranslationError(
        "All LibreTranslate mirrors failed. " + (details or "No usable endpoint.")
    )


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
        await msg.edit(f"Reply to a message and use {P}translate. Add 'ru' for Russian.")
        return

    # Translate text or a media caption only. Never download or OCR media.
    source_text = replied.text or replied.caption
    if not source_text or not source_text.strip():
        await msg.edit("❌ The replied message has no text or caption to translate.")
        return

    source_text = source_text.strip()
    if len(source_text) > MAX_INPUT_CHARS:
        await msg.edit(
            f"❌ Message is too long ({len(source_text)} characters). "
            f"Current limit: {MAX_INPUT_CHARS} characters."
        )
        return

    await msg.edit("🌐 Translating with LibreTranslate...")
    try:
        translated, detected, endpoint = await _translate_text(source_text, target)
        language_note = (
            f"\n\nDetected: <code>{html.escape(detected)}</code>"
            if detected else ""
        )
        heading = "🇷🇺 Russian translation" if target == "ru" else "🇬🇧 English translation"
        safe_translation = html.escape(translated)
        output = f"<b>{heading}</b>{language_note}\n\n{safe_translation}"
        if len(output) > 4096:
            shortened = translated
            while len(html.escape(shortened)) > 3800:
                shortened = shortened[: max(1, int(len(shortened) * 0.8))]
            output = (
                f"<b>{heading}</b>{language_note}\n\n{html.escape(shortened)}"
                "\n\n<i>Translation shortened to fit Telegram.</i>"
            )
        await msg.edit(output, parse_mode="html", disable_web_page_preview=True)
    except TranslationError as exc:
        await msg.edit(f"❌ {html.escape(str(exc))[:900]}")
    except (aiohttp.ClientError, asyncio.TimeoutError):
        await msg.edit("❌ Could not reach the translation mirrors. Check the connection and try again.")
    except Exception as exc:
        await msg.edit(f"❌ Translation failed: {html.escape(str(exc)[:250])}")
