# just.a.bot

A personal Telegram userbot based on [Levo's Userbot-by-levo](https://github.com/Levonew-LVR/Userbot-by-levo), copied with permission from the original author. This repository starts from the upstream source and will be developed independently. FFmpeg processing is currently disabled; automatic large-file splitting and generated video thumbnails are temporarily unavailable.

## Current features

- Download media from a replied-to message or supported Telegram message links.
- Batch media downloads.
- Copy/forward supported messages.
- Progress updates and operation cancellation.
- Chat utilities: delete, save, pin and unpin.
- User/chat information, ping and system status.
- Text-to-speech.
- Optional automatic media copying from configured chats.

**Important:** Telegram may restrict access to protected content. This project does not bypass Telegram's content-protection restrictions; commands can fail when Telegram does not permit an operation.

## Setup

1. Install Python.
2. Install dependencies: `pip install -r requirements.txt`
3. Copy `.env.example` to `.env` and fill in your own Telegram API credentials.
4. Generate a session string with `python session.py`.
5. Put the generated session string in `.env`, then start with `python main.py`.

Never commit `.env`, `session_string.txt`, or any Telegram session file. A session string grants access to your Telegram account.

## Configuration

- `API_ID` and `API_HASH`: your Telegram application credentials.
- `SESSION_STRING`: your private user session string.
- `CMD_PREFIX`: command prefix (default: `.`).
- `MAX_DL_SIZE_GB`: maximum download size in GB (default: `4`).
- `AUTO_COPY_SOURCE_CHAT_IDS`: optional comma-separated source chat IDs for automatic media copying.
- `AUTO_COPY_DEST_CHAT_ID`: destination chat ID for automatic media copying; leave both unset to keep it inactive.

## Attribution

See [ATTRIBUTION.md](ATTRIBUTION.md) for the upstream project and permission note.
