"""Schedule deletion of temporary informational Telegram messages."""
import asyncio
import logging

logger = logging.getLogger(__name__)


def schedule_message_delete(message, delay=3 * 60 * 60):
    """Delete an informational message after delay seconds, without blocking its handler."""
    async def _delete_later():
        await asyncio.sleep(delay)
        try:
            await message.delete()
        except Exception as exc:
            logger.debug("Could not auto-delete message %s: %s", getattr(message, "id", "?"), exc)

    asyncio.create_task(_delete_later())


async def edit_and_schedule(message, *args, delay=60, **kwargs):
    """Edit a command response and schedule that response for deletion."""
    result = await message.edit(*args, **kwargs)
    schedule_message_delete(result, delay=delay)
    return result


async def send_and_schedule(client, *args, delay=60, **kwargs):
    """Send a short-lived informational message and schedule its deletion."""
    result = await client.send_message(*args, **kwargs)
    schedule_message_delete(result, delay=delay)
    return result
