"""Shared Telegram command-status messages for queued and long-running work.

A status is keyed by the original command message ID. It deliberately reports
stages, not invented percentages; real progress bars remain owned by handlers.
"""
import time

from utils.progress import safe_edit

_statuses = {}


class CommandStatus:
    def __init__(self, message, title):
        self.message = message
        self.title = title
        self.started = time.monotonic()

    async def update(self, stage, detail=None):
        elapsed = int(time.monotonic() - self.started)
        text = f"{stage}\n\n🛠 {self.title}\n⏱ Elapsed: {elapsed}s"
        if detail:
            text += f"\n{detail}"
        await safe_edit(self.message, text)

    async def finish(self, detail=None):
        elapsed = int(time.monotonic() - self.started)
        text = f"✅ Completed\n\n🛠 {self.title}\n⏱ Total time: {elapsed}s"
        if detail:
            text += f"\n{detail}"
        await safe_edit(self.message, text)

    async def fail(self, error):
        elapsed = int(time.monotonic() - self.started)
        text = f"❌ Failed\n\n🛠 {self.title}\n⏱ Elapsed: {elapsed}s\n{str(error)[:300]}"
        await safe_edit(self.message, text)


async def start_status(client, command_message, title):
    status_message = await client.send_message(
        command_message.chat.id,
        f"📨 Received command\n\n🛠 {title}\n⏳ Preparing...",
    )
    status = CommandStatus(status_message, title)
    _statuses[command_message.id] = status
    return status


def get_status(command_message):
    return _statuses.get(getattr(command_message, "id", None))


def clear_status(command_message):
    _statuses.pop(getattr(command_message, "id", None), None)
