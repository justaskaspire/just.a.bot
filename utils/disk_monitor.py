"""Background disk-space alerts for the filesystem holding temp/."""
import asyncio
import logging
from pathlib import Path

import psutil

from config import Config
from utils.progress import fmt_bytes

logger = logging.getLogger(__name__)
TEMP_DIR = Path("temp")
ALERT_LEVELS = ((70, "WARNING"), (85, "CRITICAL"), (95, "EMERGENCY"))
_task = None


def _level_for(percent: float):
    current = (0, "NORMAL")
    for threshold, label in ALERT_LEVELS:
        if percent >= threshold:
            current = (threshold, label)
    return current


async def _disk_alert_loop(client):
    last_alert_level = 0
    interval = max(60, int(getattr(Config, "DISK_ALERT_INTERVAL_SECONDS", 300)))
    me = await client.get_me()

    while True:
        try:
            TEMP_DIR.mkdir(parents=True, exist_ok=True)
            usage = psutil.disk_usage(str(TEMP_DIR.resolve()))
            threshold, label = _level_for(usage.percent)

            if threshold > last_alert_level:
                message = (
                    f"🚨 **DISK {label}**\n\n"
                    f"Storage usage: **{usage.percent:.1f}%**\n"
                    f"Total: {fmt_bytes(usage.total)}\n"
                    f"Used: {fmt_bytes(usage.used)}\n"
                    f"Free: **{fmt_bytes(usage.free)}**\n"
                    f"Monitored path: `{TEMP_DIR.resolve()}`\n\n"
                    f"Threshold crossed: {threshold}%"
                )
                await client.send_message(me.id, message)
                last_alert_level = threshold
            elif threshold < last_alert_level:
                last_alert_level = threshold

        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Disk alert monitor check failed")

        await asyncio.sleep(interval)


def start_disk_monitor(client):
    """Start one background disk monitor task after the Telegram client starts."""
    global _task
    if _task is None or _task.done():
        _task = asyncio.create_task(_disk_alert_loop(client), name="disk-alert-monitor")
    return _task


async def stop_disk_monitor():
    """Stop the background disk monitor cleanly."""
    global _task
    if _task and not _task.done():
        _task.cancel()
        try:
            await _task
        except asyncio.CancelledError:
            pass
    _task = None
