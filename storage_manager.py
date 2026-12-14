"""Storage status, safety checks, and low-disk warnings for JustaBot."""
import asyncio
import shutil
import time
from pathlib import Path

from pyrogram import filters
from bot import app
from config import Config
from utils.progress import fmt_bytes

P = Config.CMD_PREFIX
TEMP_DIR = Path("temp")
RESERVE_BYTES = 150 * 1024 * 1024
LOW_SPACE_BYTES = 300 * 1024 * 1024
_WARNING_COOLDOWN = 30 * 60
_last_warning = 0.0
_warning_lock = asyncio.Lock()


def storage_snapshot():
    """Return filesystem and JustaBot temporary-storage statistics."""
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(TEMP_DIR)
    temp_size = 0
    temp_files = 0
    for path in TEMP_DIR.rglob("*"):
        try:
            if path.is_symlink() or not path.is_file():
                continue
            temp_size += path.stat().st_size
            temp_files += 1
        except OSError:
            continue
    safe_free = max(0, usage.free - RESERVE_BYTES)
    if usage.free <= RESERVE_BYTES:
        health = "🔴 Critical — safety reserve reached"
    elif usage.free <= LOW_SPACE_BYTES:
        health = "🟠 Low — disk space is running low"
    else:
        health = "🟢 Healthy"
    return {
        "total": usage.total, "used": usage.used, "free": usage.free,
        "safe_free": safe_free, "temp_size": temp_size,
        "temp_files": temp_files, "health": health,
    }


def has_storage(required_bytes=0):
    """Check whether a job can start while preserving the safety reserve."""
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(TEMP_DIR).free
    return free - max(0, int(required_bytes)) >= RESERVE_BYTES


async def warn_if_low_storage(client, chat_id):
    """Send a throttled warning when free space is below the low-space limit."""
    global _last_warning
    try:
        free = shutil.disk_usage(TEMP_DIR).free
    except OSError:
        return
    if free > LOW_SPACE_BYTES:
        return
    async with _warning_lock:
        now = time.monotonic()
        if now - _last_warning < _WARNING_COOLDOWN:
            return
        _last_warning = now
    try:
        await client.send_message(
            chat_id,
            "⚠️ **JustaBot storage warning**\n"
            f"Only **{fmt_bytes(free)}** disk space is free. "
            f"Keep at least **{fmt_bytes(RESERVE_BYTES)}** available for safe processing.\n"
            f"Use {P}storage to inspect storage usage."
        )
    except Exception as exc:
        print(f"[STORAGE] Could not send low-space warning: {exc}", flush=True)


def storage_dashboard():
    data = storage_snapshot()
    used_percent = data["used"] / data["total"] * 100 if data["total"] else 0
    return (
        "💾 **JUSTABOT STORAGE**\n\n"
        f"**Health:** {data['health']}\n\n"
        "**Hosting filesystem**\n"
        f"Total: {fmt_bytes(data['total'])}\n"
        f"Used: {fmt_bytes(data['used'])} ({used_percent:.1f}%)\n"
        f"Free: {fmt_bytes(data['free'])}\n"
        f"Safety reserve: {fmt_bytes(RESERVE_BYTES)}\n"
        f"Available for jobs: {fmt_bytes(data['safe_free'])}\n\n"
        "**JustaBot temporary files**\n"
        f"Files: {data['temp_files']}\n"
        f"Size: {fmt_bytes(data['temp_size'])}\n\n"
        "Note: hosting account quotas may differ from filesystem figures."
    )


@app.on_message(filters.me & filters.command("storage", prefixes=P))
async def cmd_storage(client, msg):
    parts = (msg.text or "").split(maxsplit=1)
    action = parts[1].strip().lower() if len(parts) > 1 else "status"
    if action in ("status", "check"):
        try:
            await msg.edit(storage_dashboard())
            await warn_if_low_storage(client, msg.chat.id)
        except (OSError, ValueError) as exc:
            await msg.edit(f"❌ Could not read storage statistics: {str(exc)[:200]}")
        return
    if action == "reserve":
        await msg.edit(
            "**Storage safety settings**\n\n"
            f"Safety reserve: {fmt_bytes(RESERVE_BYTES)}\n"
            f"Low-space warning threshold: {fmt_bytes(LOW_SPACE_BYTES)}\n"
            "Jobs must leave the safety reserve free before they start."
        )
        return
    await msg.edit(f"Usage: {P}storage or {P}storage reserve")
