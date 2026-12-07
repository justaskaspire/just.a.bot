"""
Core commands: ping, IDs, user info, system monitoring and temp cleanup.
"""
import asyncio
import os
import platform
import shutil
import time

import psutil
from pyrogram import filters
from pyrogram.types import Message

from bot import app
from config import Config
from utils.progress import fmt_bytes
from utils.cancel_state import get_phase

START_TIME = time.time()
P = Config.CMD_PREFIX
LIVE_STATUS_TASKS = {}


def _duration(seconds):
    seconds = max(0, int(seconds))
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours or days:
        parts.append(f"{hours}h")
    if minutes or hours or days:
        parts.append(f"{minutes}m")
    parts.append(f"{seconds}s")
    return " ".join(parts)


def _temp_usage():
    total = count = 0
    if not os.path.isdir("temp"):
        return total, count
    for root, dirs, files in os.walk("temp", followlinks=False):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for name in files:
            path = os.path.join(root, name)
            try:
                if not os.path.islink(path):
                    total += os.path.getsize(path)
                    count += 1
            except OSError:
                pass
    return total, count


def _system_report(live=False):
    cpu = psutil.cpu_percent(interval=None)
    cores = psutil.cpu_count(logical=True) or "?"
    freq = psutil.cpu_freq()
    ram = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    process = psutil.Process(os.getpid())
    try:
        process_cpu = process.cpu_percent(interval=None)
    except (psutil.Error, OSError):
        process_cpu = 0.0
    try:
        process_ram = process.memory_info().rss
        threads = process.num_threads()
    except (psutil.Error, OSError):
        process_ram, threads = 0, "?"
    try:
        net = psutil.net_io_counters()
        network = f"Received: {fmt_bytes(net.bytes_recv)}\nSent: {fmt_bytes(net.bytes_sent)}"
    except (psutil.Error, OSError):
        network = "Network counters unavailable"

    temp_bytes, temp_files = _temp_usage()
    freq_text = f"{freq.current:.0f} MHz" if freq and freq.current else "Unavailable"
    cpu_bar = "█" * round(cpu / 10) + "░" * (10 - round(cpu / 10))
    ram_bar = "█" * round(ram.percent / 10) + "░" * (10 - round(ram.percent / 10))
    disk_bar = "█" * round(disk.percent / 10) + "░" * (10 - round(disk.percent / 10))
    title = "LIVE SYSTEM MONITOR" if live else "SYSTEM REPORT"

    return (
        f"**{title}**\n"
        f"\n**🖥 CPU**\n{cpu_bar} {cpu:.1f}% | Cores: {cores}\nFrequency: {freq_text}\n"
        f"\n**🧠 RAM**\n{ram_bar} {ram.percent:.1f}%\n"
        f"Total: {fmt_bytes(ram.total)} | Used: {fmt_bytes(ram.used)}\nAvailable: {fmt_bytes(ram.available)}\n"
        f"\n**💾 DISK (/)**\n{disk_bar} {disk.percent:.1f}%\n"
        f"Total: {fmt_bytes(disk.total)} | Used: {fmt_bytes(disk.used)}\nFree: {fmt_bytes(disk.free)}\n"
        f"\n**📦 TEMP FOLDER**\nFiles: {temp_files} | Size: {fmt_bytes(temp_bytes)}\n"
        f"\n**⚙️ BOT PROCESS**\nPID: {process.pid} | CPU: {process_cpu:.1f}%\n"
        f"RAM: {fmt_bytes(process_ram)} | Threads: {threads}\n"
        f"\n**🌐 NETWORK (host counters)**\n{network}\n"
        f"\n**⏱ UPTIME**\nBot: {_duration(time.time() - START_TIME)}\n"
        f"Host: {_duration(time.time() - psutil.boot_time())}\n"
        f"\n**🐍 SOFTWARE**\nPython: {platform.python_version()}\n"
        f"OS: {platform.system()} {platform.release()}\nHostname: {platform.node() or 'Unavailable'}"
        + ("\n\nRefreshes every 5 seconds. Use .stop_status to stop." if live else "")
    )


@app.on_message(filters.me & filters.command("ping", prefixes=P))
async def cmd_ping(_, msg: Message):
    t0 = time.time()
    m = await msg.edit("Pong!")
    await m.edit(f"**Pong!** {((time.time() - t0) * 1000):.1f} ms")


@app.on_message(filters.me & filters.command("id", prefixes=P))
async def cmd_id(_, msg: Message):
    lines = [f"**Chat ID:** {msg.chat.id}"]
    if msg.reply_to_message:
        r = msg.reply_to_message
        lines.append(f"**Message ID:** {r.id}")
        if r.from_user:
            u = r.from_user
            lines.append(f"**User ID:** {u.id}")
            if u.username:
                lines.append(f"**Username:** @{u.username}")
        if r.forward_from:
            lines.append(f"**Forward from ID:** {r.forward_from.id}")
        if r.forward_from_chat:
            lines.append(f"**Forward from chat:** {r.forward_from_chat.id}")
    else:
        lines.append(f"**Message ID:** {msg.id}")
        me = await _.get_me()
        lines.append(f"**You ID:** {me.id}")
    await msg.edit("\n".join(lines))


@app.on_message(filters.me & filters.command("info", prefixes=P))
async def cmd_info(client, msg: Message):
    args = msg.text.split(None, 1)
    if msg.reply_to_message and msg.reply_to_message.from_user:
        target = msg.reply_to_message.from_user
    elif len(args) > 1:
        try:
            target = await client.get_users(args[1].strip())
        except Exception as exc:
            await msg.edit(f"❌ **Error:** {exc}")
            return
    else:
        target = await client.get_me()

    u = target
    mention = f"@{u.username}" if u.username else "no username"
    name = f"{u.first_name or ''} {u.last_name or ''}".strip() or "no name"
    dc = getattr(u, "dc_id", "?")
    premium = "Yes" if getattr(u, "is_premium", False) else "No"
    bot_flag = "Yes" if u.is_bot else "No"
    deleted = "Yes" if u.is_deleted else "No"
    scam = "Yes" if getattr(u, "is_scam", False) else "No"
    fake = "Yes" if getattr(u, "is_fake", False) else "No"
    await msg.edit(
        f"**USER INFORMATION**\n\nName: {name}\nUsername: {mention}\n"
        f"ID: {u.id}\nDC: {dc}\nPremium: {premium}\nBot: {bot_flag}\n"
        f"Deleted: {deleted}\nScam: {scam}\nFake: {fake}"
    )

@app.on_message(filters.me & filters.command("status", prefixes=P))
async def cmd_status(_, msg: Message):
    try:
        await msg.edit(_system_report())
    except Exception as exc:
        await msg.edit(f"❌ Could not read system statistics: {str(exc)[:250]}")


@app.on_message(filters.me & filters.command("live_status", prefixes=P))
async def cmd_live_status(client, msg: Message):
    user_id = client.me.id
    existing = LIVE_STATUS_TASKS.get(user_id)
    if existing and not existing.is_set():
        await msg.edit("A live status monitor is already running. Use .stop_status to stop it.")
        return
    stop_event = asyncio.Event()
    LIVE_STATUS_TASKS[user_id] = stop_event
    try:
        while not stop_event.is_set():
            try:
                await msg.edit(_system_report(live=True))
            except Exception:
                pass
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=5)
            except asyncio.TimeoutError:
                continue
    finally:
        if LIVE_STATUS_TASKS.get(user_id) is stop_event:
            LIVE_STATUS_TASKS.pop(user_id, None)


@app.on_message(filters.me & filters.command("stop_status", prefixes=P))
async def cmd_stop_status(client, msg: Message):
    stop_event = LIVE_STATUS_TASKS.get(client.me.id)
    if not stop_event:
        await msg.edit("No live status monitor is running.")
        return
    stop_event.set()
    await msg.edit("🛑 Live system monitor stopped.")


@app.on_message(filters.me & filters.command("clear_storage", prefixes=P))
async def cmd_clear_storage(client, msg: Message):
    """Delete all contents of temp/ only when no tracked operation is active."""
    active_phase = get_phase(client.me.id)
    if active_phase:
        await msg.edit(
            f"⚠️ Cleanup paused: an operation is currently {active_phase}. Try again when it finishes."
        )
        return

    deleted_files = deleted_dirs = freed_bytes = errors = 0
    await msg.edit("🧹 Clearing all temporary files...")
    try:
        os.makedirs("temp", exist_ok=True)
        for name in os.listdir("temp"):
            path = os.path.join("temp", name)
            try:
                if os.path.islink(path) or os.path.isfile(path):
                    try:
                        freed_bytes += os.path.getsize(path)
                    except OSError:
                        pass
                    os.unlink(path)
                    deleted_files += 1
                elif os.path.isdir(path):
                    for root, dirs, files in os.walk(path, followlinks=False):
                        for filename in files:
                            file_path = os.path.join(root, filename)
                            try:
                                if not os.path.islink(file_path):
                                    freed_bytes += os.path.getsize(file_path)
                            except OSError:
                                pass
                    shutil.rmtree(path)
                    deleted_dirs += 1
            except OSError:
                errors += 1
        await msg.edit(
            "🧹 **Temporary storage cleared**\n\n"
            f"Files removed: {deleted_files}\nFolders removed: {deleted_dirs}\n"
            f"Space freed: {fmt_bytes(freed_bytes)}\n"
            "Scope: every item inside temp/ (regardless of age).\n"
            f"Errors: {errors}"
        )
    except OSError as exc:
        await msg.edit(f"❌ Could not clear temporary storage: {str(exc)[:250]}")
