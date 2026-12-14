"""Container-aware resource metrics for JustaBot progress messages.

Reads cgroup counters for CPU and RAM and measures the app directory against
the configured Botkeep storage allocation. Never reports host-wide psutil data.
"""
import time
from pathlib import Path

from config import Config
from utils.formatting import fmt_bytes
from utils.storage import directory_usage

APP_DIR = Path.cwd()
STORAGE_LIMIT_BYTES = Config.BOTKEEP_STORAGE_LIMIT_BYTES

_cpu_previous = None
_storage_cache = (0.0, 0, 0)


def _read(paths):
    for path in paths:
        try:
            value = Path(path).read_text(encoding="ascii").strip()
            if value:
                return value
        except (OSError, ValueError):
            continue
    return None


def _cpu_counters():
    raw = _read(("/sys/fs/cgroup/cpu.stat",))
    if raw:
        values = dict(line.split()[:2] for line in raw.splitlines() if len(line.split()) >= 2)
        try:
            usage = int(values["usage_usec"])
            quota_raw = _read(("/sys/fs/cgroup/cpu.max",))
            if quota_raw:
                quota, period = quota_raw.split()[:2]
                limit = None if quota == "max" else int(quota) / int(period)
            else:
                limit = None
            if limit is None:
                q = _read(("/sys/fs/cgroup/cpu/cpu.cfs_quota_us",
                           "/sys/fs/cgroup/cpu,cpuacct/cpu.cfs_quota_us"))
                p = _read(("/sys/fs/cgroup/cpu/cpu.cfs_period_us",
                           "/sys/fs/cgroup/cpu,cpuacct/cpu.cfs_period_us"))
                if q and p and int(q) > 0 and int(p) > 0:
                    limit = int(q) / int(p)
            return usage, limit
        except (KeyError, ValueError, ZeroDivisionError):
            pass

    raw = _read(("/sys/fs/cgroup/cpuacct/cpuacct.usage",
                 "/sys/fs/cgroup/cpu,cpuacct/cpuacct.usage"))
    q = _read(("/sys/fs/cgroup/cpu/cpu.cfs_quota_us",
               "/sys/fs/cgroup/cpu,cpuacct/cpu.cfs_quota_us"))
    p = _read(("/sys/fs/cgroup/cpu/cpu.cfs_period_us",
               "/sys/fs/cgroup/cpu,cpuacct/cpu.cfs_period_us"))
    try:
        usage = int(raw) // 1000 if raw else None
        limit = int(q) / int(p) if q and p and int(q) > 0 and int(p) > 0 else None
        return usage, limit
    except (ValueError, ZeroDivisionError):
        return None, None


def _memory_counters():
    used_raw = _read(("/sys/fs/cgroup/memory.current",
                      "/sys/fs/cgroup/memory/memory.usage_in_bytes",
                      "/sys/fs/cgroup/memory.usage_in_bytes"))
    limit_raw = _read(("/sys/fs/cgroup/memory.max",
                       "/sys/fs/cgroup/memory/memory.limit_in_bytes",
                       "/sys/fs/cgroup/memory.limit_in_bytes"))
    try:
        used = int(used_raw) if used_raw else None
        limit = int(limit_raw) if limit_raw and limit_raw != "max" else None
        # Some cgroup v1 systems expose a huge sentinel for unlimited memory.
        if limit is not None and limit >= 2 ** 60:
            limit = None
        return used, limit
    except ValueError:
        return None, None


def _storage_usage(force=False):
    global _storage_cache
    now = time.monotonic()
    cached_at, cached_used, cached_files = _storage_cache
    if not force and now - cached_at < 10:
        return cached_used, cached_files

    used, files = directory_usage(APP_DIR)
    _storage_cache = (now, used, files)
    return used, files


def resource_line():
    """Return a compact, container-only CPU/RAM/storage line for status UIs."""
    global _cpu_previous
    now = time.monotonic()
    usage, cpu_limit = _cpu_counters()
    cpu_text = "N/A"
    if usage is not None:
        if _cpu_previous is not None:
            old_usage, old_time = _cpu_previous
            elapsed = max(0.001, now - old_time)
            cpu_seconds = max(0, usage - old_usage) / 1_000_000
            if cpu_limit:
                cpu_text = f"{cpu_seconds / elapsed / cpu_limit * 100:.1f}%"
            else:
                cpu_text = f"{cpu_seconds / elapsed * 100:.1f}% of 1 core"
        else:
            cpu_text = "sampling..."
        _cpu_previous = (usage, now)

    ram_used, ram_limit = _memory_counters()
    if ram_used is None:
        ram_text = "N/A"
    elif ram_limit:
        ram_text = f"{fmt_bytes(ram_used)}/{fmt_bytes(ram_limit)} ({min(100, ram_used / ram_limit * 100):.1f}%)"
    else:
        ram_text = f"{fmt_bytes(ram_used)} (limit unavailable)"

    storage_used, _ = _storage_usage()
    storage_limit = max(1, STORAGE_LIMIT_BYTES)
    storage_free = max(0, storage_limit - storage_used)
    return (
        f"<blockquote>CPU: {cpu_text} | "
        f"FREE { fmt_bytes(storage_free) } | "
        f"RAM {ram_text}</blockquote>"
    )


def storage_headroom_bytes():
    """Estimated remaining Botkeep allocation, not host filesystem free space."""
    used, _ = _storage_usage(force=True)
    return max(0, STORAGE_LIMIT_BYTES - used)def resource_line():
    """Return a compact, container-only CPU/RAM/storage line for status UIs."""
    global _cpu_previous
    now = time.monotonic()
    usage, cpu_limit = _cpu_counters()
    cpu_text = "N/A"
    if usage is not None:
        if _cpu_previous is not None:
            old_usage, old_time = _cpu_previous
            elapsed = max(0.001, now - old_time)
            cpu_seconds = max(0, usage - old_usage) / 1_000_000
            if cpu_limit:
                cpu_text = f"{cpu_seconds / elapsed / cpu_limit * 100:.1f}%"
            else:
                cpu_text = f"{cpu_seconds / elapsed * 100:.1f}% of 1 core"
        else:
            cpu_text = "sampling..."
        _cpu_previous = (usage, now)

    ram_used, ram_limit = _memory_counters()
    if ram_used is None:
        ram_text = "N/A"
    elif ram_limit:
        ram_text = f"{fmt_bytes(ram_used)}/{fmt_bytes(ram_limit)} ({min(100, ram_used / ram_limit * 100):.1f}%)"
    else:
        ram_text = f"{fmt_bytes(ram_used)} (limit unavailable)"

    storage_used, _ = _storage_usage()
    storage_limit = max(1, STORAGE_LIMIT_BYTES)
    storage_free = max(0, storage_limit - storage_used)
    return (
        f"<blockquote>CPU: {cpu_text} | "
        f"FREE { fmt_bytes(storage_free) } | "
        f"RAM {ram_text}</blockquote>"
    )


def storage_headroom_bytes():
    """Estimated remaining Botkeep allocation, not host filesystem free space."""
    used, _ = _storage_usage(force=True)
    return max(0, STORAGE_LIMIT_BYTES - used)
