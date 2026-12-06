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

from pyrogram import filters
from pyrogram.types import Message

from bot import app
from config import Config
from utils.progress import fmt_bytes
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
    mention = f"@{u.username}" if u.username else "sin username"
    name    = f"{u.first_name or ''} {u.last_name or ''}".strip() or "sin nombre"
    dc      = getattr(u, "dc_id", "?")
    premium = "Si" if getattr(u, "is_premium", False) else "No"
    bot_    = "Si" if u.is_bot else "No"
    deleted = "Si" if u.is_deleted else "No"
    scam    = "Si" if getattr(u, "is_scam", False) else "No"
    fake    = "Si" if getattr(u, "is_fake", False) else "No"

    text = (
        f"<b><i>INFORMACIÓN DE USUARIO</i><b>\n\n"
        f"**Nombre:** {name}\n"
        f"**Username:** {mention}\n"
        f"**ID:** `{u.id}`\n"
        f"**DC:** `{dc}`\n"
        f"**Premium:** {premium}\n"
        f"**Bot:** {bot_}\n"
        f"**Eliminado:** {deleted}\n"
        f"**Scam:** {scam}\n"
        f"**Falso:** {fake}"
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
<blockquote>**CPU:** {cpu:.1f}% Núcleos: {cpu_nucleo}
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


