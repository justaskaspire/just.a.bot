# just.a.bot

A personal Telegram userbot based on [Levo's Userbot-by-levo](https://github.com/Levonew-LVR/Userbot-by-levo), copied with permission from the original author and developed independently.

## Features

- Download media from supported YouTube, Instagram and TikTok links.
- Download media from Telegram messages and message links, including batch downloads.
- Compress videos with H.265/HEVC and H.264 fallback, including batch compression in any chat where your account can access message history and send media.
- Stream-compress Telegram videos.
- Split videos into clips, cut sections, capture screenshots and extract audio.
- Inspect media with FFprobe.
- Copy and forward messages.
- Search Telegram messages.
- Chat utilities, account/chat information, ping and system status.
- Job queue, progress updates, cancellation and temporary-storage inspection.
- Automatic deletion of temporary informational messages with restart-safe deadlines.
- Optional automatic media copying from configured chats.

AI chat, AI provider integrations, text-to-speech and message translation have been removed.

## Requirements

- Python 3.10+
- FFmpeg and FFprobe installed on the host
- Python packages from `requirements.txt`

## Setup

1. Install Python and FFmpeg/FFprobe.
2. Create and activate a virtual environment.
3. Install dependencies with `python -m pip install -r requirements.txt`.
4. Set `API_ID`, `API_HASH` and `SESSION_STRING` in the hosting environment.
5. Start with `python main.py`.

Never commit `.env`, session strings, or Telegram session files. A session string grants access to your Telegram account.

## Configuration

- `API_ID`, `API_HASH`, `SESSION_STRING`: Telegram credentials.
- `CMD_PREFIX`: command prefix, default `.`.
- `MAX_DL_SIZE_GB`: maximum download size, default `4`.
- `MESSAGE_CLEANUP_DB`: SQLite database for persistent auto-delete deadlines, default `data/message_cleanup.sqlite3`. Keep this path on persistent storage if the host replaces container filesystems.
- `AUTO_COPY_SOURCE_CHAT_IDS`: optional comma-separated source chat IDs.
- `AUTO_COPY_DEST_CHAT_ID`: destination chat ID for automatic copying.
- `INSTAGRAM_COOKIES` or `INSTAGRAM_COOKIES_FILE`: optional authenticated Instagram photo access.

## Auto-delete behavior

Temporary informational messages keep their existing deletion delays. The scheduler stores each Telegram chat ID, message ID and deadline in SQLite. On startup, it resumes pending deadlines. If a deadline passed while the bot was offline, it deletes the message after reconnecting. Temporary media outputs are not scheduled for deletion.

Telegram/network errors are retried with backoff. Messages Telegram reports as permanently unavailable are removed from the schedule.

For restart safety, the SQLite file must survive the type of restart your host performs. Set `MESSAGE_CLEANUP_DB` to a mounted persistent-volume path if your host uses ephemeral container storage.

## Compression profile

Both `.compress` and `.streamcompress` use H.265/libx265 at CRF 27 with the medium preset, yuv420p, AAC 48 kbps, and the source frame rate. If libx265 is unavailable, the bot falls back to H.264/libx264 at CRF 26. Scaling preserves aspect ratio, uses even dimensions, and does not upscale smaller sources. A larger re-encode is not uploaded.

## Video splitting

Splitting uses FFmpeg stream copy. It does not re-encode or intentionally reduce quality. Clip boundaries follow keyframes and might differ slightly from requested timestamps.

## Attribution

See `ATTRIBUTION.md` for the upstream project and permission note.
