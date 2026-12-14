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
from utils.progress import fmt_bytes, safe_edit
from storage_manager import get_storage_usage, STORAGE_LIMIT_BYTES

START_TIME = time.time()
P = Config.CMD_PREFIX
BOTKEEP_RAM_LIMIT_BYTES = Config.BOTKEEP_RAM_LIMIT_BYTES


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


def _cgroup_memory_used():
    """Read container memory usage; do not use the cgroup limit as plan RAM."""
    for path in (
        "/sys/fs/cgroup/memory.current",
        "/sys/fs/cgroup/memory/memory.usage_in_bytes",
        "/sys/fs/cgroup/memory.usage_in_bytes",
    ):
        value = _read_first((path,))
        if value:
            try:
                used = int(value)
                if used >= 0:
                    return used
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


async def _system_report(progress=None):
    """Collect fresh resource metrics and report each potentially slow phase."""
    async def stage(label):
        if progress:
            await progress(label)

    process = psutil.Process(os.getpid())
    await stage("🖥️ Measuring CPU usage...")
    cpu_limit = _cgroup_cpu_limit()
    cpu_before = _cgroup_cpu_usage()
    process_before = process.cpu_times()
    sample_started = time.monotonic()
    await asyncio.sleep(0.5)
    sample_elapsed = max(0.001, time.monotonic() - sample_started)
    cpu_after = _cgroup_cpu_usage()
    process_after = process.cpu_times()

    if cpu_before is not None and cpu_after is not None:
        used_seconds = max(0.0, (cpu_after - cpu_before) / 1_000_000)
        if cpu_limit:
            cpu_text = f"{max(0.0, used_seconds / sample_elapsed / cpu_limit * 100):.1f}% of allocated CPU"
        else:
            cpu_text = f"{used_seconds * 1000:.1f} ms CPU time (quota unavailable)"
    else:
        cpu_text = "Unavailable (container counters not exposed)"

    try:
        process_cpu_seconds = (
            process_after.user + process_after.system
            - process_before.user - process_before.system
        )
        process_cpu_text = f"{max(0.0, process_cpu_seconds / sample_elapsed * 100):.1f}% of one CPU core"
        process_ram = process.memory_info().rss
        threads = process.num_threads()
    except (psutil.Error, OSError):
        process_cpu_text, process_ram, threads = "Unavailable", None, "Unavailable"

    await stage("🧠 Measuring container memory...")
    ram_used = _cgroup_memory_used()
    if ram_used is None:
        ram_text = "Unavailable (container memory counter not exposed)"
    else:
        ram_available = max(0, BOTKEEP_RAM_LIMIT_BYTES - ram_used)
        ram_percent = ram_used / BOTKEEP_RAM_LIMIT_BYTES * 100
        ram_text = (
            f"Used: {fmt_bytes(ram_used)} / 512 MB ({ram_percent:.1f}%)\n"
            f"Available: {fmt_bytes(ram_available)}"
        )

    await stage("💾 Scanning application storage...")
    try:
        storage_result, temp_result = await asyncio.gather(
            asyncio.to_thread(get_storage_usage),
            asyncio.to_thread(_temp_usage),
        )
        storage_used, storage_files = storage_result
        temp_bytes, temp_files = temp_result
        storage_limit = max(1, STORAGE_LIMIT_BYTES)
        storage_free = max(0, storage_limit - storage_used)
        storage_percent = min(100.0, storage_used / storage_limit * 100)
        disk_text = (
            f"Used: {fmt_bytes(storage_used)} ({storage_percent:.1f}%)\n"
            f"Available: {fmt_bytes(storage_free)}\n"
            f"Allocation: {fmt_bytes(storage_limit)}\n"
            f"Files: {storage_files}"
        )
        temp_text = f"{temp_files} files · {fmt_bytes(temp_bytes)}"
    except (OSError, ValueError) as exc:
        disk_text = f"Unavailable (scan failed: {str(exc)[:120]})"
        temp_text = "Unavailable"

    await stage("📊 Preparing your system report...")
    cpu_limit_text = f"{cpu_limit:.2f} vCPU" if cpu_limit else "Unavailable"
    process_ram_text = fmt_bytes(process_ram) if process_ram is not None else "Unavailable"
    return (
        "**JUSTABOT — SYSTEM STATUS**\n"
        "\n🟢 **Bot:** Running\n"
        f"\n🖥️ **CPU**\nUsage: {cpu_text}\nAllocation: {cpu_limit_text}\n"
        f"\n🧠 **RAM**\n{ram_text}\nPlan allocation: 512 MB\n"
        f"Bot process: {process_ram_text}\n"
        f"\n💾 **STORAGE**\n{disk_text}\n"
        f"\n📦 **TEMPORARY FILES**\n{temp_text}\n"
        f"\n⚙️ **BOT PROCESS**\nPID: {process.pid} · Threads: {threads}\n"
        f"Process CPU: {process_cpu_text}\n"
        f"\n⏱️ **UPTIME**\n{_duration(time.time() - START_TIME)}\n"
        f"\n🐍 **ENVIRONMENT**\nPython {platform.python_version()} · {platform.system()}"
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


@app.on_message(filters.me & filters.command("status", prefixes=P))
async def cmd_status(_, msg: Message):
    async def show_progress(label):
        await safe_edit(msg, f"⏳ **JUSTABOT STATUS**\n\n{label}")

    await show_progress("🔎 Receiving status request...")
    try:
        report = await _system_report(progress=show_progress)
    except Exception as exc:
        report = f"❌ **Status check failed**\n\n{str(exc)[:250]}"
    await safe_edit(msg, report)
