"""Durable auto-deletion for temporary Telegram information messages.

Deletion deadlines are stored in SQLite so they survive process restarts.
The database must be placed on storage that survives container restarts.
"""
import asyncio
import logging
import os
import sqlite3
import time
from pathlib import Path

logger = logging.getLogger(__name__)

_DB_PATH = Path(os.environ.get("MESSAGE_CLEANUP_DB", "data/message_cleanup.sqlite3"))
_CLIENT = None
_WORKER_TASK = None
_WAKE_EVENT = asyncio.Event()
_WRITE_TASKS = set()
_POLL_SECONDS = 10
_PERMANENT_ERRORS = {
    "MessageIdInvalid",
    "MessageNotFound",
    "MessageToDeleteNotFound",
    "PeerIdInvalid",
    "ChatIdInvalid",
    "ChannelInvalid",
    "ChannelPrivate",
    "MessageDeleteForbidden",
}


def _connect():
    connection = sqlite3.connect(str(_DB_PATH), timeout=30)
    connection.execute("PRAGMA busy_timeout = 30000")
    return connection


def _initialize_database():
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _connect() as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA synchronous = FULL")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS scheduled_deletions (
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                delete_at REAL NOT NULL,
                retry_at REAL NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (chat_id, message_id)
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_scheduled_deletions_retry "
            "ON scheduled_deletions(retry_at)"
        )


def _upsert_record(chat_id, message_id, delete_at):
    with _connect() as connection:
        connection.execute(
            """
            INSERT INTO scheduled_deletions
                (chat_id, message_id, delete_at, retry_at, attempts)
            VALUES (?, ?, ?, ?, 0)
            ON CONFLICT(chat_id, message_id) DO UPDATE SET
                delete_at = excluded.delete_at,
                retry_at = excluded.retry_at,
                attempts = 0
            """,
            (int(chat_id), int(message_id), float(delete_at), float(delete_at)),
        )


def _get_due_records(now):
    with _connect() as connection:
        return connection.execute(
            """
            SELECT chat_id, message_id, attempts
            FROM scheduled_deletions
            WHERE retry_at <= ?
            ORDER BY retry_at ASC
            LIMIT 100
            """,
            (float(now),),
        ).fetchall()


def _remove_record(chat_id, message_id):
    with _connect() as connection:
        connection.execute(
            "DELETE FROM scheduled_deletions WHERE chat_id = ? AND message_id = ?",
            (int(chat_id), int(message_id)),
        )


def _retry_record(chat_id, message_id, attempts, delay):
    next_attempt = int(attempts) + 1
    retry_at = time.time() + max(5, min(float(delay), 3600))
    with _connect() as connection:
        connection.execute(
            """
            UPDATE scheduled_deletions
            SET attempts = ?, retry_at = ?
            WHERE chat_id = ? AND message_id = ?
            """,
            (next_attempt, retry_at, int(chat_id), int(message_id)),
        )


def _track_write(task):
    _WRITE_TASKS.add(task)
    task.add_done_callback(_WRITE_TASKS.discard)


async def _store_message(chat_id, message_id, delete_at):
    try:
        await asyncio.to_thread(_upsert_record, chat_id, message_id, delete_at)
        _WAKE_EVENT.set()
    except Exception:
        logger.exception(
            "Could not persist auto-delete for chat %s message %s",
            chat_id,
            message_id,
        )


async def _delete_due_messages():
    records = await asyncio.to_thread(_get_due_records, time.time())
    for chat_id, message_id, attempts in records:
        try:
            await _CLIENT.delete_messages(chat_id, message_id)
        except Exception as exc:
            error_name = type(exc).__name__
            if error_name in _PERMANENT_ERRORS:
                logger.info(
                    "Auto-delete target is no longer deletable: chat=%s message=%s (%s)",
                    chat_id,
                    message_id,
                    error_name,
                )
                await asyncio.to_thread(_remove_record, chat_id, message_id)
                continue

            flood_wait = getattr(exc, "value", None)
            delay = flood_wait if error_name == "FloodWait" and isinstance(
                flood_wait, (int, float)
            ) else min(30 * (2 ** min(int(attempts), 6)), 1800)
            logger.warning(
                "Auto-delete retry scheduled for chat %s message %s: %s",
                chat_id,
                message_id,
                exc,
            )
            await asyncio.to_thread(
                _retry_record, chat_id, message_id, attempts, delay
            )
        else:
            await asyncio.to_thread(_remove_record, chat_id, message_id)


async def _worker():
    while True:
        _WAKE_EVENT.clear()
        try:
            await _delete_due_messages()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Auto-delete worker cycle failed")

        try:
            await asyncio.wait_for(_WAKE_EVENT.wait(), timeout=_POLL_SECONDS)
        except asyncio.TimeoutError:
            pass


async def start_cleanup_worker(client, db_path=None):
    """Initialize persistent storage and resume all pending deletion deadlines."""
    global _CLIENT, _DB_PATH, _WORKER_TASK
    if _WORKER_TASK and not _WORKER_TASK.done():
        return

    if db_path is not None:
        _DB_PATH = Path(db_path)
    _CLIENT = client
    await asyncio.to_thread(_initialize_database)
    _WAKE_EVENT.set()
    _WORKER_TASK = asyncio.create_task(_worker(), name="durable-message-cleanup")


async def stop_cleanup_worker():
    """Stop the worker cleanly and wait for scheduled database writes."""
    global _WORKER_TASK, _CLIENT
    if _WRITE_TASKS:
        await asyncio.gather(*tuple(_WRITE_TASKS), return_exceptions=True)

    if _WORKER_TASK:
        _WORKER_TASK.cancel()
        await asyncio.gather(_WORKER_TASK, return_exceptions=True)
        _WORKER_TASK = None
    _CLIENT = None


def schedule_message_delete(message, delay=3 * 60 * 60):
    """Persist a message deletion deadline without blocking its handler."""
    if _CLIENT is None:
        logger.error("Auto-delete worker is not running; message was not scheduled")
        return

    chat = getattr(message, "chat", None)
    chat_id = getattr(chat, "id", None)
    message_id = getattr(message, "id", None)
    if chat_id is None or message_id is None:
        logger.warning("Cannot schedule auto-delete: message has no chat/message ID")
        return

    # Command and informational outputs have a maximum lifetime of 10 seconds.
    delete_at = time.time() + min(10.0, max(0.0, float(delay)))
    task = asyncio.create_task(_store_message(chat_id, message_id, delete_at))
    _track_write(task)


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
