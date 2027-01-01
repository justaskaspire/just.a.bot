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
from utils.message_cleanup import schedule_message_delete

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
    system_cpu_before = psutil.cpu_times()
    sample_started = time.monotonic()
    await asyncio.sleep(0.5)
    sample_elapsed = max(0.001, time.monotonic() - sample_started)
    container_cpu_after = _cgroup_cpu_usage()
    process_cpu_after = process.cpu_times()
    system_cpu_after = psutil.cpu_times()

    if container_cpu_before is not None and container_cpu_after is not None:
        used_seconds = max(0.0, (container_cpu_after - container_cpu_before) / 1_000_000)
        if cpu_limit:
            cpu_percent = max(0.0, used_seconds / sample_elapsed / cpu_limit * 100)
            container_cpu_text = f"{cpu_percent:.1f}% of quota"
        else:
            container_cpu_text = f"{used_seconds * 1000:.1f} ms CPU time; quota unavailable"
    else:
        container_cpu_text = "Unavailable (container CPU counters not exposed)"

    # psutil's CPU counters describe the system visible to the container,
    # not necessarily the container's own CPU allocation.
    try:
        system_total = sum(system_cpu_after)
        system_before_total = sum(system_cpu_before)
        total_delta = max(0.0, system_total - system_before_total)
        idle_delta = max(0.0, system_cpu_after.idle - system_cpu_before.idle)
        system_cpu_percent = (
            max(0.0, min(100.0, (total_delta - idle_delta) / total_delta * 100))
            if total_delta > 0 else None
        )
        system_cpu_text = (
            f"{system_cpu_percent:.1f}% (system-visible)"
            if system_cpu_percent is not None else "Unavailable"
        )
    except (psutil.Error, AttributeError, TypeError):
        system_cpu_text = "Unavailable"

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
            f"Container: {fmt_bytes(ram_used)} / {fmt_bytes(ram_limit)} "
            f"({ram_percent:.1f}%)\n"
            f"Container available: {fmt_bytes(max(0, ram_limit - ram_used))}"
        )
    else:
        # Do not mislabel host/system memory as container memory.
        ram_text = "Container: Unavailable (cgroup memory counters/limit not exposed)"
        try:
            system_memory = psutil.virtual_memory()
            ram_text += (
                f"\nSystem-visible: {fmt_bytes(system_memory.used)} / "
                f"{fmt_bytes(system_memory.total)} ({system_memory.percent:.1f}%)"
                f"\nSystem-visible available: {fmt_bytes(system_memory.available)}"
            )
        except (psutil.Error, OSError):
            ram_text += "\nSystem-visible memory: Unavailable"

    try:
        disk = psutil.disk_usage(os.path.abspath("temp"))
        disk_text = (
            f"Filesystem total: {fmt_bytes(disk.total)}\n"
            f"Used: {fmt_bytes(disk.used)} ({disk.percent:.1f}%)\n"
            f"Free: {fmt_bytes(disk.free)}\n"
            "Note: OS filesystem figures; Bothosting account quota may be different."
        )
    except (OSError, ValueError):
        disk_text = "Unavailable (filesystem statistics could not be read)"

    temp_bytes, temp_files = _temp_usage()
    cpu_limit_text = f"{cpu_limit:.3f} vCPU quota" if cpu_limit else "Unavailable"
    process_ram_text = fmt_bytes(process_ram) if process_ram is not None else "Unavailable"

    return (
        "◈ **just.a.bot · SYSTEM STATUS**\n"
        f"\n**🖥 CPU**\nContainer: {container_cpu_text}\n"
        f"System-visible: {system_cpu_text}\nBot process: {process_cpu_text}\nQuota: {cpu_limit_text}\n"
        f"\n**🧠 RAM**\n{ram_text}\n"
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
    m = await msg.edit("◈ Checking Telegram connection…")
    result = await m.edit(f"✓ **just.a.bot · Connection** {((time.time() - t0) * 1000):.1f} ms")
    schedule_message_delete(result, delay=60)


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
    result = await msg.edit("\n".join(lines))
    schedule_message_delete(result, delay=60)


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
            result = await msg.edit(f"❌ **Error:** {exc}")
            schedule_message_delete(result)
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
    result = await msg.edit(
        f"◈ **just.a.bot · USER INFORMATION**\n\nName: {name}\nUsername: {mention}\n"
        f"ID: {u.id}\nDC: {dc}\nPremium: {premium}\nBot: {bot_flag}\n"
        f"Deleted: {deleted}\nScam: {scam}\nFake: {fake}"
    )
    schedule_message_delete(result)

@app.on_message(filters.me & filters.command("status", prefixes=P))
async def cmd_status(_, msg: Message):
    try:
        result = await msg.edit(await _system_report())
        schedule_message_delete(result, delay=60)
    except Exception as exc:
        await msg.edit(f"✕ **System status unavailable** {str(exc)[:250]}")


@app.on_message(filters.me & filters.command("clear_storage", prefixes=P))
async def cmd_clear_storage(client, msg: Message):
    """Delete all contents of temp/ only when no tracked operation is active."""
    active_phase = get_phase(client.me.id)
    if active_phase:
        result = await msg.edit(
            f"⚠️ Cleanup paused: an operation is currently {active_phase}. Try again when it finishes."
        )
        schedule_message_delete(result, delay=60)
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
        result = await msg.edit(
            "✓ **just.a.bot · Storage cleared**\n\n"
            f"Files removed: {deleted_files}\nFolders removed: {deleted_dirs}\n"
            f"Space freed: {fmt_bytes(freed_bytes)}\n"
            "Scope: every item inside temp/ (regardless of age).\n"
            f"Errors: {errors}"
        )
        schedule_message_delete(result, delay=60)
    except OSError as exc:
        result = await msg.edit(f"❌ Could not clear temporary storage: {str(exc)[:250]}")
        schedule_message_delete(result, delay=60)
