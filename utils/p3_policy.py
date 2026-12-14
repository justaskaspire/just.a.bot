"""Small pure policy helpers used by the P3 safety checks."""


def should_auto_copy(source_chat_id, destination_chat_id, configured_source_ids, message_chat_id):
    if not destination_chat_id or not source_chat_id:
        return False
    if source_chat_id not in configured_source_ids:
        return False
    if destination_chat_id in configured_source_ids:
        return False
    return message_chat_id == source_chat_id and message_chat_id != destination_chat_id


def is_drm_protected(info):
    return bool(info and info.get("has_drm") is True)


def gemini_api_headers(api_key):
    """Keep the Gemini key in the documented header, never in the URL."""
    return {"x-goog-api-key": api_key, "Content-Type": "application/json"}


def is_telegram_content_protected(message):
    """Return the Telegram-provided protected-content flag without bypassing it."""
    return bool(message and getattr(message, "has_protected_content", False))
