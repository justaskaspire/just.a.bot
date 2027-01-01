"""Local Unix-socket bridge for controlling the already-running userbot."""

import asyncio
import json
import os
import stat
from pathlib import Path

from bot import app
from config import Config

SOCKET_PATH = Path(__file__).resolve().parent.parent / "temp" / "terminal.sock"
MAX_REQUEST_BYTES = 64 * 1024


class TerminalBridge:
    def __init__(self):
        self.server = None

    async def start(self):
        SOCKET_PATH.parent.mkdir(parents=True, exist_ok=True)

        if SOCKET_PATH.exists() or SOCKET_PATH.is_symlink():
            try:
                mode = SOCKET_PATH.lstat().st_mode
                if stat.S_ISSOCK(mode):
                    SOCKET_PATH.unlink()
                else:
                    raise RuntimeError(
                        f"Refusing to replace non-socket path: {SOCKET_PATH}"
                    )
            except FileNotFoundError:
                pass

        self.server = await asyncio.start_unix_server(
            self._handle_client,
            path=str(SOCKET_PATH),
            limit=MAX_REQUEST_BYTES,
        )
        os.chmod(SOCKET_PATH, 0o600)

    async def stop(self):
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()
            self.server = None

        try:
            SOCKET_PATH.unlink()
        except FileNotFoundError:
            pass

    async def _handle_client(self, reader, writer):
        try:
            raw = await asyncio.wait_for(reader.readline(), timeout=15)
            if not raw or len(raw) > MAX_REQUEST_BYTES:
                raise ValueError("Empty or oversized request")

            request = json.loads(raw.decode("utf-8"))
            if not isinstance(request, dict):
                raise ValueError("Request must be a JSON object")

            response = await self._dispatch(request)
        except asyncio.TimeoutError:
            response = {"ok": False, "error": "Request timed out"}
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            response = {"ok": False, "error": str(exc)}
        except Exception:
            response = {"ok": False, "error": "Request failed. Check the bot log."}

        try:
            writer.write((json.dumps(response, ensure_ascii=False) + "\n").encode())
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async def _dispatch(self, request):
        action = request.get("action")

        if action == "status":
            return {"ok": True, "status": "online", "bridge": "connected"}

        if action == "me":
            me = await app.get_me()
            return {
                "ok": True,
                "id": me.id,
                "name": " ".join(
                    part for part in (me.first_name, me.last_name) if part
                ),
                "username": me.username,
            }

        if action == "send":
            chat_id = request.get("chat_id")
            message = request.get("message")

            if not isinstance(chat_id, (str, int)) or not str(chat_id).strip():
                raise ValueError("A valid chat ID or username is required")
            if not isinstance(message, str) or not message.strip():
                raise ValueError("Message text is required")
            if len(message) > 4096:
                raise ValueError("Message exceeds Telegram's 4096-character limit")

            sent = await app.send_message(chat_id, message)
            command_executed = False

            # Messages sent through the API do not reliably re-enter this
            # client's own incoming update handlers. Route only terminal
            # requests for .status directly to the existing status handler.
            command = message.strip()
            is_saved_messages = str(chat_id).strip().lower() == "me"
            if is_saved_messages and command == f"{Config.CMD_PREFIX}status":
                from plugins.core import cmd_status

                await cmd_status(app, sent)
                command_executed = True

            return {
                "ok": True,
                "message_id": sent.id,
                "chat_id": sent.chat.id,
                "command_executed": command_executed,
            }

        raise ValueError("Unknown action. Use send, status, or me.")


bridge = TerminalBridge()
