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
from plugins.message_info import inspect_message

START_TIME = time.time()
P = Config.CMD_PREFIX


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


# Bothosting Spark/free-plan allocation supplied by the owner.
# Disk quota usage is deliberately NOT inferred from host filesystem statistics.
PLAN_RAM_BYTES = 256 * 1024 * 1024
PLAN_DISK_BYTES = 512 * 1024 * 1024
_last_cpu_sample = None


def _read_first(paths):
    for path in paths:
        try:
            with open(path, "r", encoding="ascii") as f:
                value = f.read().strip()
            if value:
                return value
        except (OSError, ValueError):
            continue
    return None


def _cgroup_memory():
    # cgroup v2
    current = _read_first(("/sys/fs/cgroup/memory.current",))
    limit = _read_first(("/sys/fs/cgroup/memory.max",))
    if current and limit and limit != "max":
        try:
            used, total = int(current), int(limit)
            if 0 < total < (1 << 60):
                return used, total
        except ValueError:
            pass

    # cgroup v1
    current = _read_first((
        "/sys/fs/cgroup/memory/memory.usage_in_bytes",
        "/sys/fs/cgroup/memory.usage_in_bytes",
    ))
    limit = _read_first((
        "/sys/fs/cgroup/memory/memory.limit_in_bytes",
        "/sys/fs/cgroup/memory.limit_in_bytes",
    ))
    if current and limit:
        try:
            used, total = int(current), int(limit)
            if 0 < total < (1 << 60):
                return used, total
        except ValueError:
            pass
    return None


def _cgroup_cpu_limit():
    # cgroup v2 cpu.max: quota period; "max period" means no cgroup quota.
    value = _read_first(("/sys/fs/cgroup/cpu.max",))
    if value:
        try:
            quota, period = value.split()[:2]
            if quota != "max" and int(period) > 0:
                return int(quota) / int(period)
        except (ValueError, ZeroDivisionError):
            pass

    # cgroup v1
    quota = _read_first((
        "/sys/fs/cgroup/cpu/cpu.cfs_quota_us",
        "/sys/fs/cgroup/cpu,cpuacct/cpu.cfs_quota_us",
    ))
    period = _read_first((
        "/sys/fs/cgroup/cpu/cpu.cfs_period_us",
        "/sys/fs/cgroup/cpu,cpuacct/cpu.cfs_period_us",
    ))
    try:
        if quota and period and int(quota) > 0 and int(period) > 0:
            return int(quota) / int(period)
    except ValueError:
        pass
    return None


def _cgroup_cpu_usage():
    # Returns cumulative CPU time in microseconds.
    value = _read_first(("/sys/fs/cgroup/cpu.stat",))
    if value:
        for line in value.splitlines():
            key, _, raw = line.partition(" ")
            if key == "usage_usec":
                try:
                    return int(raw.strip())
                except ValueError:
                    pass

    value = _read_first((
        "/sys/fs/cgroup/cpuacct/cpuacct.usage",
        "/sys/fs/cgroup/cpu,cpuacct/cpuacct.usage",
    ))
    try:
        return int(value) // 1000 if value else None
    except ValueError:
        return None


def _workspace_usage():
    # This is only the deployed application directory footprint, NOT the
    # hosting platform's complete disk-quota accounting.
    total = 0
    for root, dirs, files in os.walk(".", followlinks=False):
        dirs[:] = [d for d in dirs if d != ".git" and not os.path.islink(os.path.join(root, d))]
        for name in files:
            path = os.path.join(root, name)
            try:
                if not os.path.islink(path):
                    total += os.path.getsize(path)
            except OSError:
                pass
    return total


def _system_report(include_workspace=True):
    global _last_cpu_sample

    # RAM: use the container cgroup, never psutil's host-wide memory figures.
    memory = _cgroup_memory()
    if memory:
        ram_used, ram_limit = memory
        ram_available = max(0, ram_limit - ram_used)
        ram_percent = min(100.0, ram_used / ram_limit * 100)
        ram_bar = "█" * round(ram_percent / 10) + "░" * (10 - round(ram_percent / 10))
        ram_text = (
            f"{ram_bar} {ram_percent:.1f}%\n"
            f"Limit: {fmt_bytes(ram_limit)} | Used: {fmt_bytes(ram_used)}\n"
            f"Available: {fmt_bytes(ram_available)}"
        )
    else:
        ram_used = ram_limit = None
        ram_text = "Container memory limit: Unavailable\nUsage: Unavailable"

    # CPU: calculate usage from cumulative cgroup CPU time, normalized to
    # the cgroup quota (e.g. 0.25 CPU = 25% of the allocated CPU).
    cpu_limit = _cgroup_cpu_limit()
    cpu_total = _cgroup_cpu_usage()
    now = time.monotonic()
    cpu_percent = None
    if cpu_limit and cpu_total is not None and _last_cpu_sample is not None:
        previous_time, previous_total = _last_cpu_sample
        elapsed = now - previous_time
        if elapsed > 0:
            cpu_percent = max(0.0, (cpu_total - previous_total) / 1_000_000 / elapsed / cpu_limit * 100)
            cpu_percent = min(100.0, cpu_percent)
    if cpu_total is not None:
        _last_cpu_sample = (now, cpu_total)

    if cpu_limit:
        cpu_limit_text = f"{cpu_limit:.2f} vCPU"
    else:
        cpu_limit_text = "Unavailable"
    if cpu_percent is None:
        cpu_text = f"Usage: Measuring… | Allocated: {cpu_limit_text}"
    else:
        bar_count = max(0, min(10, round(cpu_percent / 10)))
        cpu_bar = "█" * bar_count + "░" * (10 - bar_count)
        cpu_text = f"{cpu_bar} {cpu_percent:.1f}% of allocation | Allocated: {cpu_limit_text}"

    process = psutil.Process(os.getpid())
    try:
        process_ram = process.memory_info().rss
        threads = process.num_threads()
        process_cpu = process.cpu_percent(interval=None)
    except (psutil.Error, OSError):
        process_ram, threads, process_cpu = 0, "?", 0.0

    temp_bytes, temp_files = _temp_usage()
    workspace_text = fmt_bytes(_workspace_usage()) if include_workspace else "Not scanned during live refresh"
    disk_text = (
        f"Plan allocation: {fmt_bytes(PLAN_DISK_BYTES)}\n"
        "Used: Unavailable (hosting quota accounting is not exposed to the container)\n"
        "Free: Unavailable\n"
        f"App directory footprint: {workspace_text} (not total quota usage)"
    )

    return (
        "**JUSTABOT RESOURCE STATUS**\n"
        f"\n**🖥 CPU (CONTAINER)**\n{cpu_text}\n"
        f"\n**🧠 RAM (CONTAINER)**\n{ram_text}\n"
        f"\n**💾 DISK (BOTHOSTING PLAN)**\n{disk_text}\n"
        f"\n**📦 TEMP FOLDER**\nFiles: {temp_files} | Size: {fmt_bytes(temp_bytes)}\n"
        f"\n**⚙️ BOT PROCESS**\nPID: {process.pid} | Process CPU: {process_cpu:.1f}%\n"
        f"RAM: {fmt_bytes(process_ram)} | Threads: {threads}\n"
        f"\n**⏱ UPTIME**\nBot: {_duration(time.time() - START_TIME)}\n"
        f"\n**🐍 SOFTWARE**\nPython: {platform.python_version()}"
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
    if msg.reply_to_message:
        await inspect_message(client, msg)
        return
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


# One live monitor per chat. Refreshing is deliberately limited to once every 5 seconds.
_LIVE_MONITORS = {}


async def _run_live_monitor(status_message, key, stop_event):
    try:
        while not stop_event.is_set():
            try:
                report = _system_report(include_workspace=False)
                await status_message.edit(
                    report + f"\n\n🔄 **Live refresh:** every 5 seconds | `{P}stoplive` to stop"
                )
            except Exception as exc:
                print(f"[LIVE] monitor stopped after Telegram update error: {exc}", flush=True)
                break
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=5)
            except asyncio.TimeoutError:
                pass
    finally:
        _LIVE_MONITORS.pop(key, None)
        if stop_event.is_set():
            try:
                await status_message.edit(
                    _system_report(include_workspace=False) + "\n\n⏹ **Live monitoring stopped.**"
                )
            except Exception:
                pass


@app.on_message(filters.me & filters.command("live", prefixes=P))
async def cmd_live(_, msg: Message):
    key = (msg.chat.id, _.me.id)
    existing = _LIVE_MONITORS.get(key)
    if existing and not existing[1].done():
        await msg.edit(f"🔄 Live status is already running. Use `{P}stoplive` to stop it.")
        return
    stop_event = asyncio.Event()
    task = asyncio.create_task(_run_live_monitor(msg, key, stop_event))
    _LIVE_MONITORS[key] = (stop_event, task)


@app.on_message(filters.me & filters.command("stoplive", prefixes=P))
async def cmd_stop_live(_, msg: Message):
    key = (msg.chat.id, _.me.id)
    existing = _LIVE_MONITORS.get(key)
    if not existing or existing[1].done():
        await msg.edit("ℹ️ No live status monitor is running in this chat.")
        return
    stop_event, task = existing
    stop_event.set()
    await msg.edit("⏹ Stopping live status...")
    await task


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
