"""Offline translation using locally installed Argos Translate models."""
import asyncio
import os
from pathlib import Path

import psutil
from langdetect import detect, LangDetectException
from pyrogram import filters
from pyrogram.types import Message

from bot import app
from config import Config

P = Config.CMD_PREFIX
MAX_TEXT_CHARS = 4000
MIN_INSTALL_FREE_BYTES = 500 * 1024 * 1024


def _normalize_language(code: str) -> str:
    code = (code or "").lower().replace("_", "-")
    return {"zh-cn": "zh", "zh-tw": "zt"}.get(code, code.split("-", 1)[0])


def _translate_sync(text: str, source_code: str, target_code: str) -> str:
    import argostranslate.translate

    languages = argostranslate.translate.get_installed_languages()
    source = next((item for item in languages if item.code == source_code), None)
    target = next((item for item in languages if item.code == target_code), None)
    if source is None or target is None:
        raise RuntimeError(
            f"No installed Argos language model for {source_code} → {target_code}. "
            f"Install it with {P}translate install {source_code} {target_code}."
        )
    translation = source.get_translation(target)
    if translation is None:
        raise RuntimeError(
            f"No translation model for {source_code} → {target_code}. "
            f"Install it with {P}translate install {source_code} {target_code}."
        )
    return translation.translate(text)


def _install_model_sync(source_code: str, target_code: str) -> str:
    import argostranslate.package

    temp_dir = Path("temp")
    temp_dir.mkdir(exist_ok=True)
    free = psutil.disk_usage(str(temp_dir.resolve())).free
    if free < MIN_INSTALL_FREE_BYTES:
        raise RuntimeError(
            "At least 500 MB of free disk space is required before installing a language model."
        )

    argostranslate.package.update_package_index()
    packages = argostranslate.package.get_available_packages()
    package = next(
        (
            item for item in packages
            if item.from_code == source_code and item.to_code == target_code
        ),
        None,
    )
    if package is None:
        if source_code in {"uz", "tg", "tj"} or target_code in {"uz", "tg", "tj"}:
            raise RuntimeError(
                "The official Argos package index currently has no Uzbek or Tajik model. "
                "This language pair cannot be installed with this offline translator."
            )
        raise RuntimeError(
            f"Argos has no published direct package for {source_code} → {target_code}."
        )

    package_path = package.download()
    try:
        argostranslate.package.install_from_path(package_path)
    finally:
        try:
            os.remove(package_path)
        except OSError:
            pass
    return f"Installed offline model: {source_code} → {target_code}"


def _detect_language(text: str) -> str:
    try:
        return _normalize_language(detect(text))
    except LangDetectException as exc:
        raise RuntimeError("Could not detect the source language. Try a longer message.") from exc


@app.on_message(filters.me & filters.command("translate", prefixes=P))
async def cmd_translate(client, msg: Message):
    args = (msg.text or "").split(None, 3)
    if len(args) >= 2 and args[1].lower() == "install":
        if len(args) != 4:
            await msg.edit(
                f"Usage: `{P}translate install <source> <target>`\n"
                f"Example: `{P}translate install ru en`"
            )
            return
        source_code, target_code = _normalize_language(args[2]), _normalize_language(args[3])
        status = await msg.edit(f"📦 Installing free offline model: {source_code} → {target_code}...")
        try:
            result = await asyncio.to_thread(_install_model_sync, source_code, target_code)
            await status.edit(f"✅ {result}")
        except Exception as exc:
            await status.edit(f"❌ Translation model installation failed: {str(exc)[:700]}")
        return

    if len(args) < 2:
        await msg.edit(
            f"🌍 **TRANSLATE**\n"
            f"Reply to text and use `{P}translate en` to translate into English.\n"
            f"Or use `{P}translate ru en <text>` to set both languages.\n"
            f"Install a model: `{P}translate install ru en`"
        )
        return

    source_code = None
    if len(args) >= 4 and len(args[1]) in (2, 3) and len(args[2]) in (2, 3):
        source_code = _normalize_language(args[1])
        target_code = _normalize_language(args[2])
        text = args[3] if len(args) == 4 else ""
    else:
        target_code = _normalize_language(args[1])
        remainder = (msg.text or "").split(None, 2)
        text = remainder[2] if len(remainder) >= 3 else ""

    if not text and msg.reply_to_message:
        replied = msg.reply_to_message
        text = replied.text or replied.caption or ""
    if not text:
        await msg.edit(f"Reply to a text message or use `{P}translate <target> <text>`.")
        return
    if len(text) > MAX_TEXT_CHARS:
        await msg.edit(f"❌ Text is too long. Limit: {MAX_TEXT_CHARS} characters.")
        return

    status = await msg.edit("🌍 Detecting language and translating offline...")
    try:
        if source_code is None:
            source_code = await asyncio.to_thread(_detect_language, text)
        if source_code == target_code:
            await status.edit("ℹ️ The detected source language is already the target language.")
            return
        result = await asyncio.to_thread(_translate_sync, text, source_code, target_code)
        await status.edit(
            f"🌍 **Translation** ({source_code} → {target_code})\n\n{result}"
        )
    except Exception as exc:
        await status.edit(f"❌ Translation failed: {str(exc)[:850]}")
