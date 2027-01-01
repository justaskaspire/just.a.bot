"""Command-line client for the running just.a.bot terminal bridge."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

SOCKET_PATH = Path(__file__).resolve().parent.parent / "temp" / "terminal.sock"


async def request(payload):
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_unix_connection(str(SOCKET_PATH)),
            timeout=5,
        )
    except (FileNotFoundError, ConnectionRefusedError, asyncio.TimeoutError):
        print("just.a.bot bridge is offline. Start or restart the userbot first.")
        return 1

    try:
        writer.write((json.dumps(payload, ensure_ascii=False) + "\n").encode())
        await writer.drain()
        raw = await asyncio.wait_for(reader.readline(), timeout=30)
        if not raw:
            print("Bridge closed the connection without a response.")
            return 1
        result = json.loads(raw.decode("utf-8"))
    except (OSError, asyncio.TimeoutError, json.JSONDecodeError) as exc:
        print(f"Bridge communication failed: {exc}")
        return 1
    finally:
        writer.close()
        await writer.wait_closed()

    if not result.get("ok"):
        print(f"Error: {result.get('error', 'Unknown error')}")
        return 1

    action = payload["action"]
    if action == "send":
        print("✓ Message sent through the running just.a.bot session.")
        print(f"  Chat ID: {result['chat_id']}")
        print(f"  Message ID: {result['message_id']}")
    elif action == "status":
        print("✓ just.a.bot is online. Terminal bridge is connected.")
    elif action == "me":
        print(f"✓ Telegram account: {result.get('name') or 'Unknown'}")
        print(f"  ID: {result['id']}")
        if result.get("username"):
            print(f"  Username: @{result['username']}")
    return 0


def main():
    parser = argparse.ArgumentParser(
        prog="tgctl",
        description="Control the already-running just.a.bot Telegram session.",
    )
    subparsers = parser.add_subparsers(dest="action", required=True)

    send_parser = subparsers.add_parser("send", help="Send a text message")
    send_parser.add_argument("chat_id", help="Telegram chat ID or username")
    send_parser.add_argument("message", help="Message text")

    subparsers.add_parser("status", help="Check the bridge connection")
    subparsers.add_parser("me", help="Show the connected Telegram account")

    args = parser.parse_args()
    payload = {"action": args.action}
    if args.action == "send":
        payload.update(chat_id=args.chat_id, message=args.message)

    raise SystemExit(asyncio.run(request(payload)))


if __name__ == "__main__":
    main()
