"""Testable automatic-copy operation used by the Telegram plugin."""


async def copy_media_if_allowed(client, message, destination_chat_id, configured_source_ids):
    source_chat_id = getattr(getattr(message, "chat", None), "id", None)
    if not destination_chat_id or not source_chat_id:
        return False
    if source_chat_id not in configured_source_ids:
        return False
    if destination_chat_id in configured_source_ids or source_chat_id == destination_chat_id:
        return False
    await client.copy_message(destination_chat_id, source_chat_id, message.id)
    return True
