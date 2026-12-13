from pyrogram import filters
import os
from pyrogram.types import Message
from config import Config
from bot import app
from plugins.chat import *
from plugins.copy_ch import *
from plugins.core import *
from plugins.downloader import *
from plugins.Forward import *
from plugins.tools import *
from plugins.compressor import *
from plugins.stream_compressor import *
from plugins.audio_extractor import *
from plugins.splitter import *
from plugins.screenshot import *
from plugins.cut import *
from plugins.translate import *
from plugins.message_info import *
from plugins.ffprobe import *
from plugins.social_downloader import *
from plugins.ai import *
from plugins.ai_manager_controls import *
from plugins.advanced_search import *
from utils.jobs import *
from storage_manager import *

P = Config.CMD_PREFIX
VERSION = "v0.5.0-beta.1"

HELP_TEXT = """
🤖 JUSTABOT · {version}

🔵 <code>{p}dl</code> — Download videos, photos and other supported media from YouTube, Instagram and TikTok.
🔵 <code>{p}get</code> — Download media from a Telegram message or a linked Telegram message.
🔵 <code>{p}batch</code> — Download a range of Telegram messages.
🔵 <code>{p}ren</code> — Forward messages from a linked Telegram message ID.
🔵 <code>{p}renfull</code> — Forward messages with original source attribution.

🟣 <code>{p}info</code> — Display user information or basic details about replied-to media.
🟣 <code>{p}size</code> — Display the file size in MB.
🟣 <code>{p}ffprobe</code> — Show advanced video and audio technical information.

🟠 <code>{p}compress</code> — Standard video compression with download + encoding progress (unchanged).\n🟠 <code>{p}streamcompress</code> — Stream Telegram video into FFmpeg to avoid saving the original input file locally.\n🟠 <code>{p}jobs</code> — View the running job, waiting jobs and recent results.
🟠 <code>{p}pausejobs</code> — Finish the current job, then pause jobs.
🟠 <code>{p}startjobs</code> — Start or resume paused waiting jobs.
🟠 <code>{p}clearjobs</code> — Remove all waiting jobs (does not stop the running job).
🟠 <code>{p}canceljob ID</code> — Cancel one waiting job, e.g. <code>{p}canceljob 2</code>.
🟠 <code>{p}cut</code> — Extract a video section using start and end times.
🟠 <code>{p}split</code> — Split a video into clips of a specified duration.
🟠 <code>{p}screenshot</code> — Capture frames from a video at intervals or specific timestamps.
🟠 <code>{p}extractaudio</code> — Extract audio from videos in MP3, M4A, WAV, AAC or FLAC.

🟢 <code>{p}storage</code> — Inspect disk usage and temporary storage.
🟢 <code>{p}storage reserve</code> — Show the configured storage safety reserve.

🟣 <code>{p}ai</code> — Multi-provider AI chat with automatic fallback, media analysis, web search, URL inspection, and built-in knowledge of JustaBot commands. AI explains commands but never executes them. Use <code>{p}ai reset</code> to clear chat memory and <code>{p}ai status</code> to inspect providers.
🟣 <code>{p}translate</code> — Translate replied messages into your chosen language.
🟣 <code>{p}tts</code> — Convert text into speech.

🔎 <b>ADVANCED SEARCH</b>
⚪ <code>{p}search</code> / <code>{p}find</code> — Search recent dialogs or one selected chat; supports in:, from:, after:, before:, type:.
⚪ <code>{p}media video</code> — Search for media by type.
⚪ <code>{p}links</code> / <code>{p}files</code> — Find links or documents.
⚪ <code>{p}index @chat [limit]</code> — Explicitly index up to 5,000 recent messages from one chat.
⚪ <code>{p}index status/list/remove/clear</code> — Manage locally indexed messages.
⚪ <code>{p}duplicates @chat</code> — Find duplicate text in that chat's local index.

⚪ <code>{p}ping</code> — Check Telegram latency.
⚪ <code>{p}status</code> — Display a one-time bot and system status report.
⚪ <code>{p}id</code> — Retrieve Telegram user, chat and message IDs.
⚪ <code>{p}del</code> — Delete replied-to messages or message ranges.
⚪ <code>{p}cancel</code> — Cancel only the running job and pause the remaining jobs.
""".strip()


@app.on_message(filters.me & filters.command("help", prefixes=P))
async def cmd_help(_, msg: Message):
    await msg.edit(HELP_TEXT.format(p=P, version=VERSION))
