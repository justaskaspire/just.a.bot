"""
Core commands: ping, IDs and system monitoring.
"""
import asyncio
import os
import platform
import time

import psutil
from pyrogram import filters
from pyrogram.types import Message

from bot import app
from config import Config
from utils.progress import fmt_bytes
from storage_manager import get_storage_usage, STORAGE_LIMIT_BYTES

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
    candidates = (
        ("/sys/fs/cgroup/memory.current", "/sys/fs/cgroup/memory.max"),
        ("/sys/fs/cgroup/memory/memory.usage_in_bytes",
         "/sys/fs/cgroup/memory/memory.limit_in_bytes"),
        ("/sys/fs/cgroup/memory.usage_in_bytes",
         "/sys/fs/cgroup/memory.limit_in_bytes"),
    )
    for current_path, limit_path in candidates:
        current = _read_first((current_path,))
        limit = _read_first((limit_path,))
        if not current or not limit or limit == "max":
            continue
        try:
            used, total = int(current), int(limit)
            if 0 < total < (1 << 60):
                return used, total
        except ValueError:
            continue
    return None


def _cgroup_cpu_limit():
    value = _read_first(("/sys/fs/cgroup/cpu.max",))
    if value:
        try:
            quota, period = value.split()[:2]
            if quota != "max" and int(period) > 0:
                return int(quota) / int(period)
        except (ValueError, ZeroDivisionError):
            pass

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


async def _system_report():
    # Take two real samples over a short interval; do not reuse stale CPU readings.
    process = psutil.Process(os.getpid())
    cpu_limit = _cgroup_cpu_limit()
    container_cpu_before = _cgroup_cpu_usage()
    process_cpu_before = process.cpu_times()
    sample_started = time.monotonic()
    await asyncio.sleep(0.5)
    sample_elapsed = max(0.001, time.monotonic() - sample_started)
    container_cpu_after = _cgroup_cpu_usage()
    process_cpu_after = process.cpu_times()

    if container_cpu_before is not None and container_cpu_after is not None:
        used_seconds = max(0.0, (container_cpu_after - container_cpu_before) / 1_000_000)
        if cpu_limit:
            cpu_percent = max(0.0, used_seconds / sample_elapsed / cpu_limit * 100)
            cpu_text = f"{cpu_percent:.1f}% of quota over {sample_elapsed:.2f}s sample"
        else:
            cpu_text = f"{used_seconds * 1000:.1f} ms CPU time during {sample_elapsed:.2f}s sample; quota unavailable"
    else:
        cpu_text = "Unavailable (container CPU counters not exposed)"

    try:
        process_cpu_seconds = (
            (process_cpu_after.user + process_cpu_after.system)
            - (process_cpu_before.user + process_cpu_before.system)
        )
        process_cpu_percent = max(0.0, process_cpu_seconds / sample_elapsed * 100)
        process_cpu_text = f"{process_cpu_percent:.1f}% of one CPU core during sample"
        process_ram = process.memory_info().rss
        threads = process.num_threads()
    except (psutil.Error, OSError):
        process_cpu_text = "Unavailable"
        process_ram, threads = None, "Unavailable"

    memory = _cgroup_memory()
    if memory:
        ram_used, ram_limit = memory
        ram_percent = ram_used / ram_limit * 100
        ram_text = (
            f"Used: {fmt_bytes(ram_used)} / Limit: {fmt_bytes(ram_limit)} "
            f"({ram_percent:.1f}%)\n"
            f"Available by cgroup accounting: {fmt_bytes(max(0, ram_limit - ram_used))}"
        )
    else:
        ram_text = "Unavailable (container memory counters/limit not exposed)"

    try:
        storage_used, storage_files = get_storage_usage()
        storage_limit = max(1, STORAGE_LIMIT_BYTES)
        storage_free = max(0, storage_limit - storage_used)
        storage_percent = min(100.0, storage_used / storage_limit * 100)
        disk_text = (
            f"Botkeep allocation: {fmt_bytes(storage_limit)}\\n"
            f"Application files used: {fmt_bytes(storage_used)} ({storage_percent:.1f}%)\\n"
            f"Estimated available: {fmt_bytes(storage_free)}\\n"
            f"Files counted: {storage_files}\\n"
            "Measured from the application directory; not host filesystem capacity."
        )
    except (OSError, ValueError):
        disk_text = "Unavailable (application storage scan failed)"

    temp_bytes, temp_files = _temp_usage()
    cpu_limit_text = f"{cpu_limit:.3f} vCPU quota" if cpu_limit else "Unavailable"
    process_ram_text = fmt_bytes(process_ram) if process_ram is not None else "Unavailable"

    return (
        "**JUSTABOT RESOURCE STATUS — SNAPSHOT**\n"
        f"\n**🖥 CPU (CONTAINER)**\nUsage: {cpu_text}\nQuota: {cpu_limit_text}\n"
        f"\n**🧠 RAM (CONTAINER)**\n{ram_text}\n"
        f"\n**💾 DISK (FILESYSTEM)**\n{disk_text}\n"
        f"\n**📦 TEMP FOLDER**\nFiles: {temp_files} | Size: {fmt_bytes(temp_bytes)}\n"
        f"\n**⚙️ BOT PROCESS**\nPID: {process.pid}\n"
        f"RAM: {process_ram_text} | Threads: {threads}\n"
        f"CPU: {process_cpu_text}\n"
        f"\n**⏱ UPTIME**\nBot: {_duration(time.time() - START_TIME)}\n"
        f"\n**🐍 SOFTWARE**\nPython: {platform.python_version()}\n"
        f"OS: {platform.platform()}"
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


def _is_message_not_modified(exc):
    """Telegram raises this when an edit would leave the message unchanged."""
    return (
        exc.__class__.__name__.lower() == "messagenotmodified"
        or "MESSAGE_NOT_MODIFIED" in str(exc).upper()
    )


@app.on_message(filters.me & filters.command("status", prefixes=P))
async def cmd_status(_, msg: Message):
    try:
        report = await _system_report()
    except Exception as exc:
        report = f"❌ Could not read system statistics: {str(exc)[:250]}"

    try:
        await msg.edit(report)
    except Exception as exc:
        # Re-running .status can produce an identical report. That is a
        # successful no-op, not a system-statistics failure.
        if _is_message_not_modified(exc):
            return
        raise
