"""Storage dashboard and temporary-storage reporting.

Independent from the existing .compress implementation.
"""
import os
import shutil
from pathlib import Path

from pyrogram import filters

from bot import app
from config import Config
from utils.progress import fmt_bytes
from utils.message_cleanup import edit_and_schedule

P = Config.CMD_PREFIX
TEMP_DIR = Path("temp")
RESERVE_BYTES = 150 * 1024 * 1024


def _temp_usage():
    total = count = 0
    if not TEMP_DIR.exists():
        return total, count
    for root, dirs, files in os.walk(TEMP_DIR, followlinks=False):
        dirs[:] = [name for name in dirs if not (Path(root) / name).is_symlink()]
        for name in files:
            path = Path(root) / name
            try:
                if not path.is_symlink() and path.is_file():
                    total += path.stat().st_size
                    count += 1
            except OSError:
                continue
    return total, count


def _snapshot():
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    disk = shutil.disk_usage(TEMP_DIR)
    temp_bytes, temp_files = _temp_usage()
    safe_free = max(0, disk.free - RESERVE_BYTES)
    if disk.free <= RESERVE_BYTES:
        health = "🔴 CRITICAL — below safety reserve"
    elif disk.free <= RESERVE_BYTES * 2:
        health = "🟠 LOW — approaching safety reserve"
    else:
        health = "🟢 HEALTHY"
    return disk, temp_bytes, temp_files, safe_free, health


def _dashboard():
    disk, temp_bytes, temp_files, safe_free, health = _snapshot()
    used_percent = (disk.used / disk.total * 100) if disk.total else 0
    return (
        "💾 **JUSTABOT STORAGE MANAGER**\n\n"
        f"**Health:** {health}\n\n"
        "**Filesystem**\n"
        f"Total: {fmt_bytes(disk.total)}\n"
        f"Used: {fmt_bytes(disk.used)} ({used_percent:.1f}%)\n"
        f"Free: {fmt_bytes(disk.free)}\n"
        f"Safety reserve: {fmt_bytes(RESERVE_BYTES)}\n"
        f"Free above reserve: {fmt_bytes(safe_free)}\n\n"
        "**Temporary files**\n"
        f"Files: {temp_files}\n"
        f"Size: {fmt_bytes(temp_bytes)}\n\n"
        "⚠️ Filesystem figures may differ from the hosting provider's account quota.\n\n"
        f"Command: {P}storage reserve"
    )


@app.on_message(filters.me & filters.command("storage", prefixes=P))
async def cmd_storage(client, msg):
    parts = (msg.text or "").split(maxsplit=1)
    action = parts[1].strip().lower() if len(parts) > 1 else "status"

    if action == "status":
        try:
            await edit_and_schedule(msg,_dashboard())
        except (OSError, ValueError) as exc:
            await edit_and_schedule(msg,f"❌ Could not read storage statistics: {str(exc)[:200]}")
        return

    if action == "reserve":
        await edit_and_schedule(msg,
            "**Storage safety reserve**\n\n"
            f"Configured reserve: {fmt_bytes(RESERVE_BYTES)}\n"
            "This currently reports a safety threshold; it does not yet block "
            "downloads or processing jobs."
        )
        return

    await edit_and_schedule(msg,
        f"Usage: {P}storage · {P}storage reserve"
    )
