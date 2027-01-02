# ◈ just.a.bot | Edition 2027

Your Telegram workspace for media processing, downloads, search and utilities.

A personal Telegram userbot based on [Levo's Userbot-by-levo](https://github.com/Levonew-LVR/Userbot-by-levo), copied with permission from the original author and developed independently.

> One workspace. Your Telegram tools.

## ◈ Features

- 📥 Create expiring HTTPS links for Telegram media with `.dl`.
- 🌐 Download YouTube, Instagram and TikTok media with `.sdl`.
- 📩 Download Telegram media from messages and links, including batch downloads.
- 🎞 Compress videos with H.265/HEVC and H.264 fallback.
- 🌊 Stream-compress Telegram videos.
- ✂️ Split videos, cut sections, capture screenshots and extract audio.
- 🔎 Inspect media with FFprobe and search Telegram messages.
- 🔁 Copy and forward messages.
- ⚙️ Manage heavy jobs with a sequential queue, progress updates and cancellation.
- 🧹 Automatically delete temporary informational messages with restart-safe deadlines.
- 📦 Inspect and manage temporary storage.
- 🔄 Optionally copy media automatically from configured chats.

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
- `DL_PUBLIC_BASE_URL`: public InstaBox HTTPS URL for port 3000. Defaults to the current published URL.
- `DL_SERVER_PORT`: local HTTP server port, default `3000`.
- `DL_STORAGE_DIR`: download storage directory, default `downloads`.
- `MESSAGE_CLEANUP_DB`: SQLite database for persistent auto-delete deadlines, default `data/message_cleanup.sqlite3`. Keep this path on persistent storage if your host replaces container filesystems.
- `AUTO_COPY_SOURCE_CHAT_IDS`: optional comma-separated source chat IDs.
- `AUTO_COPY_DEST_CHAT_ID`: destination chat ID for automatic copying.
- `INSTAGRAM_COOKIES` or `INSTAGRAM_COOKIES_FILE`: optional authenticated Instagram photo access.

## Telegram HTTPS downloads

Reply to a Telegram message containing a file or supported media and send `.dl` to create a token-protected HTTPS link. Use `.dl <URL>` for YouTube, Instagram or TikTok, with optional `audio` or `photo` mode. The social-only alias is `.sdl`. Telegram files are downloaded to InstaBox. Links expire after 24 hours, and expired files are removed by the cleanup worker. The public port does not expose directory listings. Keep InstaBox port 3000 published and set `DL_PUBLIC_BASE_URL` if its public URL changes.

Use `.sdl <url>` for YouTube, Instagram and TikTok downloads.

## Auto-delete behavior

Temporary informational messages keep their configured deletion delays. The scheduler stores each Telegram chat ID, message ID and deadline in SQLite. On startup, it resumes pending deadlines. If a deadline passed while the bot was offline, it deletes the message after reconnecting. Temporary media outputs are not scheduled for deletion.

Telegram/network errors are retried with backoff. Messages Telegram reports as permanently unavailable are removed from the schedule.

For restart safety, the SQLite file must survive the type of restart your host performs. Set `MESSAGE_CLEANUP_DB` to a mounted persistent-volume path if your host uses ephemeral container storage.

## Compression profile

Both `.cp` and `.sc` use H.265/libx265 at CRF 27 with the medium preset, yuv420p, AAC 48 kbps, and the source frame rate. If libx265 is unavailable, the bot falls back to H.264/libx264 at CRF 26. Scaling preserves aspect ratio, uses even dimensions, and does not upscale smaller sources. A larger re-encode is not uploaded.

## Video splitting

Splitting uses FFmpeg stream copy. It does not re-encode or intentionally reduce quality. Clip boundaries follow keyframes and might differ slightly from requested timestamps.

## 📜 Attribution

See `ATTRIBUTION.md` for the upstream project and permission note.

---

◈ just.a.bot · Edition 2027
