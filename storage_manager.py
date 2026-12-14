"""Botkeep-aware storage reporting.

Botkeep Free advertises a 1 GB storage allocation. The host filesystem can be
much larger, so never use shutil.disk_usage() as the bot's storage quota.
"""
from pathlib import Path

from pyrogram import filters

from bot import app
from config import Config
from utils.formatting import fmt_bytes
from utils.storage import directory_usage

P = Config.CMD_PREFIX
APP_DIR = Path.cwd()
TEMP_DIR = APP_DIR / "temp"
# Botkeep Free storage allocation. Override if the panel shows a different
# allocation: BOTKEEP_STORAGE_LIMIT_BYTES=<bytes>.
STORAGE_LIMIT_BYTES = Config.BOTKEEP_STORAGE_LIMIT_BYTES
RESERVE_BYTES = Config.BOTKEEP_STORAGE_RESERVE_BYTES


def get_storage_usage():
    """Return measured app-directory bytes and file count."""
    return directory_usage(APP_DIR)


def _temp_usage():
    return directory_usage(TEMP_DIR) if TEMP_DIR.exists() else (0, 0)


def _dashboard():
    used, file_count = get_storage_usage()
    temp_bytes, temp_files = _temp_usage()
    limit = max(1, STORAGE_LIMIT_BYTES)
    available = max(0, limit - used)
    free_above_reserve = max(0, available - RESERVE_BYTES)
    percent = used / limit * 100

    if available <= RESERVE_BYTES:
        health = "🔴 CRITICAL — at or below safety reserve"
    elif available <= RESERVE_BYTES * 2:
        health = "🟠 LOW — approaching safety reserve"
    else:
        health = "🟢 HEALTHY"

    return (
        "💾 **JUSTABOT STORAGE MANAGER**\n\n"
        f"**Health:** {health}\n\n"
        "**Botkeep storage allocation**\n"
        f"Limit: {fmt_bytes(limit)}\n"
        f"Used: {fmt_bytes(used)} ({percent:.1f}%)\n"
        f"Available: {fmt_bytes(available)}\n"
        f"Safety reserve: {fmt_bytes(RESERVE_BYTES)}\n"
        f"Free above reserve: {fmt_bytes(free_above_reserve)}\n"
        f"Files counted: {file_count}\n\n"
        "**Temporary files (included above)**\n"
        f"Files: {temp_files}\n"
        f"Size: {fmt_bytes(temp_bytes)}\n\n"
        "Usage is measured by scanning the application directory; it is an "
        "estimate of the Botkeep allocation, not a host-filesystem reading. "
        "Files stored outside this directory may not be included."
    )


@app.on_message(filters.me & filters.command("storage", prefixes=P))
async def cmd_storage(client, msg):
    parts = (msg.text or "").split(maxsplit=1)
    action = parts[1].strip().lower() if len(parts) > 1 else "status"

    if action == "status":
        try:
            await msg.edit(_dashboard())
        except (OSError, ValueError) as exc:
            await msg.edit(f"❌ Could not read storage usage: {str(exc)[:200]}")
        return

    if action == "reserve":
        await msg.edit(
            "**Storage safety reserve**\n\n"
            f"Configured reserve: {fmt_bytes(RESERVE_BYTES)}\n"
            f"Configured Botkeep allocation: {fmt_bytes(STORAGE_LIMIT_BYTES)}\n"
            "The reserve is a warning threshold. It does not block writes."
        )
        return

    await msg.edit(f"Usage: {P}storage · {P}storage reserve")
