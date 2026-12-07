# just.a.bot

A personal Telegram userbot based on [Levo's Userbot-by-levo](https://github.com/Levonew-LVR/Userbot-by-levo), copied with permission from the original author. This repository starts from the upstream source and is developed independently.

## Current features

- Download media from a replied-to message or supported Telegram message links.
- Batch media downloads.
- Split a replied-to video into independently playable clips using `.split <minutes>`.
- Trim a replied-to video using `.trim <start> <end>`; use `.trim exact <start> <end>` for accurate re-encoding.
- Compress videos using FFmpeg.
- Offline text translation using locally installed Argos Translate language models.
- Automatic disk-space alerts at 70%, 85%, and 95% usage.
- Copy/forward supported messages.
- Progress updates and operation cancellation.
- Chat utilities: delete, save, pin and unpin.
- User/chat information, ping and system status.
- Text-to-speech.
- Optional automatic media copying from configured chats.

## Translation

Translation uses Argos Translate and local language models; it does not call a paid API or require a subscription.

- Reply to a text message and use `.translate en` to translate it into English.
- Use `.translate ru en <text>` to specify both source and target languages.
- Install a model with `.translate install ru en`.
- Language model downloads require internet access and consume server storage. Models are kept installed locally after the temporary package archive is removed.

The official Argos package index currently includes Russian ↔ English models but does not list Uzbek or Tajik models. Those languages are therefore not currently available through this offline translator. Available pairs depend on the official package index and installed models.

## Video trimming

- `.trim 00:01:20 00:02:30` extracts the requested section using FFmpeg stream copy. This is fast and does not re-encode, but cut points can shift to nearby keyframes.
- `.trim exact 00:01:20 00:02:30` re-encodes the clip for more accurate cut points. This uses more CPU and can slightly reduce quality.
- FFmpeg and FFprobe must be installed on the hosting environment.
- The command checks available disk space and the configured maximum download size, and removes its temporary files when finished.

## Disk alerts

The bot checks the filesystem containing its `temp/` directory every 5 minutes by default and sends a Telegram Saved Messages alert when usage crosses 70%, 85%, or 95%. It sends one alert per upward threshold crossing rather than repeating the same warning every check. Set `DISK_ALERT_INTERVAL_SECONDS` to change the interval (minimum 60 seconds).

## Setup

1. Install Python.
2. Install FFmpeg and FFprobe on the host.
3. Install Python dependencies: `pip install -r requirements.txt`.
4. Copy `.env.example` to `.env` and fill in your own Telegram API credentials.
5. Generate a session string with `python session.py`.
6. Put the generated session string in `.env`, then start with `python main.py`.

Never commit `.env`, `session_string.txt`, or any Telegram session file. A session string grants access to your Telegram account.

## Configuration

- `API_ID` and `API_HASH`: your Telegram application credentials.
- `SESSION_STRING`: your private user session.
- `CMD_PREFIX`: command prefix (default: `.`).
- `MAX_DL_SIZE_GB`: maximum download size in GB (default: `4`).
- `DISK_ALERT_INTERVAL_SECONDS`: disk monitor interval in seconds (default: `300`).
- `AUTO_COPY_SOURCE_CHAT_IDS`: optional comma-separated source chat IDs for automatic media copying.
- `AUTO_COPY_DEST_CHAT_ID`: destination chat ID for automatic media copying; leave both unset to keep it inactive.

## Attribution

See [ATTRIBUTION.md](ATTRIBUTION.md) for the upstream project and permission note.
