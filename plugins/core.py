"""
plugins/core.py — Comandos esenciales del userbot.

Comandos:
  .ping      — latencia al servidor de Telegram
  .alive     — estado del userbot
  .id        — ID del chat / mensaje / usuario
  .info      — info detallada de un usuario
"""
import time
import platform
import datetime
import asyncio
from pathlib import Path

from pyrogram import filters
from pyrogram.types import Message

from bot import app
from config import Config
from utils.progress import fmt_bytes
from utils.cancel_state import get_phase
from datetime import datetime

START_TIME = time.time()
P = Config.CMD_PREFIX


# ── .ping ──────────────────────────────────────────────────────────────────────
@app.on_message(filters.me & filters.command("ping", prefixes=P))
async def cmd_ping(_, msg: Message):
    t0 = time.time()
    m  = await msg.edit("Pong!")
    ms = (time.time() - t0) * 1000
    await m.edit(f"**Pong!** `{ms:.1f} ms`")

# ── .id ───────────────────────────────────────────────────────────────────────
@app.on_message(filters.me & filters.command("id", prefixes=P))
async def cmd_id(_, msg: Message):
    lines = [f"**Chat ID:** `{msg.chat.id}`"]

    if msg.reply_to_message:
        r = msg.reply_to_message
        lines.append(f"**Message ID:** `{r.id}`")
        if r.from_user:
            u = r.from_user
            lines.append(f"**User ID:** `{u.id}`")
            if u.username:
                lines.append(f"**Username:** @{u.username}")
        if r.forward_from:
            lines.append(f"**Forward from ID:** `{r.forward_from.id}`")
        if r.forward_from_chat:
            lines.append(f"**Forward from chat:** `{r.forward_from_chat.id}`")
    else:
        lines.append(f"**Message ID:** `{msg.id}`")
        me = await _.get_me()
        lines.append(f"**You ID:** `{me.id}`")

    await msg.edit("\n".join(lines))


# ── .info ─────────────────────────────────────────────────────────────────────
@app.on_message(filters.me & filters.command("info", prefixes=P))
async def cmd_info(client, msg: Message):
    args  = msg.text.split(None, 1)
    target = None

    if msg.reply_to_message and msg.reply_to_message.from_user:
        target = msg.reply_to_message.from_user
    elif len(args) > 1:
        try:
            target = await client.get_users(args[1].strip())
        except Exception as e:
            await msg.edit(f"❌ **Error:** `{e}`"); return
    else:
        target = await client.get_me()

    u = target
    mention = f"@{u.username}" if u.username else "no username"
    name    = f"{u.first_name or ''} {u.last_name or ''}".strip() or "no name"
    dc      = getattr(u, "dc_id", "?")
    premium = "Yes" if getattr(u, "is_premium", False) else "No"
    bot_    = "Yes" if u.is_bot else "No"
    deleted = "Yes" if u.is_deleted else "No"
    scam    = "Yes" if getattr(u, "is_scam", False) else "No"
    fake    = "Yes" if getattr(u, "is_fake", False) else "No"

    text = (
        f"<b><i>USER INFORMATION</i><b>\n\n"
        f"**Name:** {name}\n"
        f"**Username:** {mention}\n"
        f"**ID:** `{u.id}`\n"
        f"**DC:** `{dc}`\n"
        f"**Premium:** {premium}\n"
        f"**Bot:** {bot_}\n"
        f"**Deleted:** {deleted}\n"
        f"**Scam:** {scam}\n"
        f"**Fake:** {fake}"
    )
    await msg.edit(text)

# estadísticaa del vps o estado 
@app.on_message(filters.me & filters.command("status", prefixes=P))
async def cmd_sysinfo(_, msg: Message):
    try:
        import psutil
        cpu  = psutil.cpu_percent(interval=1)
        cpu_nucleo = psutil.cpu_count()
        ram  = psutil.virtual_memory()
        disk = psutil.disk_usage("/")
        boot_time = psutil.boot_time()
        uptime = datetime.now() - datetime.fromtimestamp(boot_time)
        uptime_str = str(uptime).split('.')[0]

        def pct_bar(pct):
            filled = round(pct / 100 * 8)
            return "█" * filled + "░" * (8 - filled)


        text = f"""
**SYSTEMS INFORMATION**
<blockquote>**CPU:** {cpu:.1f}% Cores: {cpu_nucleo}
**RAM:** {pct_bar(ram.percent)} {ram.percent:.1f}%
**{fmt_bytes(ram.total)} - {fmt_bytes(ram.available)} Free**
**Disk:** {pct_bar(ram.percent)} {disk.percent:.1f}%
**{fmt_bytes(disk.total)} - {fmt_bytes(disk.free)} Free**

Time active {uptime_str}</blockquote>

<b><i>Python {platform.python_version()} | {platform.system()} {platform.release()}</i></b>
        """
    except ImportError:
        text = f"""
**Install psutil for more information**
<blockquote>Python `{platform.python_version()}`
`{platform.system()} {platform.release()}`</blockquote>
        """
    await msg.edit(text)




# ── .clear_storage ────────────────────────────────────────────────────────────
@app.on_message(filters.me & filters.command("clear_storage", prefixes=P))
async def cmd_clear_storage(client, msg: Message):
    """Delete only stale files inside temp/, leaving recent/active work untouched."""
    active_phase = get_phase(client.me.id)
    if active_phase:
        await msg.edit(
            f"⚠️ Storage cleanup paused: an operation is currently {active_phase}. "
            "Try again after it finishes."
        )
        return

    temp_dir = Path("temp")
    cutoff = time.time() - (24 * 60 * 60)
    deleted_files = 0
    freed_bytes = 0
    errors = 0

    await msg.edit("🧹 Checking temporary storage...")

    try:
        temp_dir.mkdir(parents=True, exist_ok=True)

        # Only files older than 24 hours are eligible. Never follow or delete symlinks.
        paths = sorted(
            temp_dir.rglob("*"),
            key=lambda item: len(item.parts),
            reverse=True,
        )
        for path in paths:
            try:
                if path.is_symlink():
                    continue
                if path.is_file():
                    stat = path.stat()
                    if stat.st_mtime < cutoff:
                        size = stat.st_size
                        path.unlink()
                        deleted_files += 1
                        freed_bytes += size
                elif path.is_dir():
                    # Remove folders only when empty; recent files keep their folders safe.
                    try:
                        path.rmdir()
                    except OSError:
                        pass
            except OSError:
                errors += 1

        await msg.edit(
            "🧹 **Storage cleanup complete**\n\n"
            f"Files deleted: `{deleted_files}`\n"
            f"Space freed: `{fmt_bytes(freed_bytes)}`\n"
            "Safety: files newer than 24 hours were kept.\n"
            f"Cleanup errors: `{errors}`"
        )
    except OSError as exc:
        await msg.edit(
            f"❌ Could not clean temporary storage: `{str(exc)[:300]}`"
        )
