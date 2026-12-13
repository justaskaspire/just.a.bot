"""Storage dashboard and safe temporary-file cleanup.

Independent from the existing .compress implementation.
"""
import os
import shutil
from pathlib import Path

from pyrogram import filters

from bot import app
from config import Config
from utils.cancel_state import get_phase
import utils.job_queue as job_queue
from utils.job_queue import _format_jobs
from utils.progress import fmt_bytes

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


def _remove_temp_contents():
    files = folders = freed = errors = 0
    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    for item in TEMP_DIR.iterdir():
        try:
            if item.is_symlink() or item.is_file():
                try:
                    if not item.is_symlink():
                        freed += item.stat().st_size
                except OSError:
                    pass
                item.unlink()
                files += 1
            elif item.is_dir():
                for root, dirs, names in os.walk(item, followlinks=False):
                    dirs[:] = [name for name in dirs if not (Path(root) / name).is_symlink()]
                    for name in names:
                        path = Path(root) / name
                        try:
                            if not path.is_symlink() and path.is_file():
                                freed += path.stat().st_size
                        except OSError:
                            pass
                shutil.rmtree(item)
                folders += 1
        except OSError:
            errors += 1
    return files, folders, freed, errors


def _dashboard():
    disk, temp_bytes, temp_files, safe_free, health = _snapshot()
    return (
        "💾 **JUSTABOT STORAGE MANAGER**\n\n"
        f"**Health:** {health}\n\n"
        "**Filesystem**\n"
        f"Total: {fmt_bytes(disk.total)}\n"
        f"Used: {fmt_bytes(disk.used)} ({disk.percent:.1f}%)\n"
        f"Free: {fmt_bytes(disk.free)}\n"
        f"Safety reserve: {fmt_bytes(RESERVE_BYTES)}\n"
        f"Free above reserve: {fmt_bytes(safe_free)}\n\n"
        "**Temporary files**\n"
        f"Files: {temp_files}\n"
        f"Size: {fmt_bytes(temp_bytes)}\n\n"
        "⚠️ Filesystem figures may differ from the hosting provider's account quota.\n\n"
        f"Commands: {P}storage check · {P}storage clean · "
        f"{P}storage reserve · {P}storage jobs"
    )


@app.on_message(filters.me & filters.command("storage", prefixes=P))
async def cmd_storage(client, msg):
    parts = (msg.text or "").split(maxsplit=1)
    action = parts[1].strip().lower() if len(parts) > 1 else "status"

    if action in ("status", "check"):
        try:
            await msg.edit(_dashboard())
        except (OSError, ValueError) as exc:
            await msg.edit(f"❌ Could not read storage statistics: {str(exc)[:200]}")
        return

    if action == "reserve":
        await msg.edit(
            "**Storage safety reserve**\n\n"
            f"Configured reserve: {fmt_bytes(RESERVE_BYTES)}\n"
            "This currently reports a safety threshold; it does not yet block "
            "downloads or processing jobs."
        )
        return

    if action == "jobs":
        await msg.edit("📋 **Media jobs**\n\n" + _format_jobs())
        return

    if action == "clean":
        # Check tracked operations, the running queue job, and waiting jobs.
        active_phase = get_phase(client.me.id)
        if active_phase or job_queue._active or job_queue._pending:
            await msg.edit(
                "⚠️ Cleanup blocked: a media job is running or waiting in the queue. "
                "Wait until the queue is empty, then retry."
            )
            return
        await msg.edit("🧹 Cleaning temporary files...")
        # Recheck after the Telegram edit yields control to the event loop.
        if get_phase(client.me.id) or job_queue._active or job_queue._pending:
            await msg.edit("⚠️ Cleanup cancelled: a media job started. Wait until the queue is empty, then retry.")
            return
        try:
            files, folders, freed, errors = _remove_temp_contents()
            await msg.edit(
                "🧹 **Temporary cleanup complete**\n\n"
                f"Files removed: {files}\n"
                f"Folders removed: {folders}\n"
                f"Space freed: {fmt_bytes(freed)}\n"
                f"Errors: {errors}\n\n"
                "Scope: contents of temp/ only."
            )
        except OSError as exc:
            await msg.edit(f"❌ Cleanup failed: {str(exc)[:200]}")
        return

    await msg.edit(
        f"Usage: {P}storage · {P}storage check · {P}storage clean · "
        f"{P}storage reserve · {P}storage jobs"
    )
