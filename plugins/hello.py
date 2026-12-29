from pyrogram import filters
from pyrogram.types import Message
from config import Config
from bot import app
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
from plugins.message_info import *
from plugins.ffprobe import *
from plugins.social_downloader import *
from plugins.advanced_search import *
from utils.jobs import *
from storage_manager import *
from utils.message_cleanup import schedule_message_delete

P = Config.CMD_PREFIX
VERSION = "v0.6.0"

HELP_TEXT = """
🎆✨ HAPPY NEW YEAR 2027 ✨🎆
        🤖 JUSTABOT · {version}
       Your personal Telegram toolkit

━━━━━━━━━━━━━━━━━━━━
📥 DOWNLOAD & FORWARD
🔹 <code>{p}dl</code> — Download media from YouTube, Instagram and TikTok.
🔹 <code>{p}get</code> — Download media from a Telegram message or link.
🔹 <code>{p}batch</code> — Download a range of Telegram messages.
🔹 <code>{p}ren</code> — Forward messages from a linked message ID.
🔹 <code>{p}renfull</code> — Forward with original source attribution.

━━━━━━━━━━━━━━━━━━━━
🔎 INFO & SEARCH
🔹 <code>{p}info</code> — User or replied-media information.
🔹 <code>{p}size</code> — Show file size.
🔹 <code>{p}ffprobe</code> — Inspect media technical details.
🔹 <code>{p}find &lt;query&gt;</code> — Search messages across your Telegram chats.
🔹 <code>{p}id</code> — Get Telegram IDs.

━━━━━━━━━━━━━━━━━━━━
🎬 VIDEO TOOLS
🔹 <code>{p}compress</code> — Compress one video or a batch.
🔹 <code>{p}sc</code> — Stream a Telegram video into FFmpeg.
🔹 <code>{p}cut</code> — Extract a section using start and end times.
🔹 <code>{p}split</code> — Split a video into clips.
🔹 <code>{p}screenshot</code> — Capture frames from a video.
🔹 <code>{p}extractaudio</code> — Extract audio from a video.

━━━━━━━━━━━━━━━━━━━━
⚙️ JOB CONTROL
🔹 <code>{p}jobs</code> — View running, waiting and recent jobs.
🔹 <code>{p}pausejobs</code> — Pause after the current job finishes.
🔹 <code>{p}startjobs</code> — Resume waiting jobs.
🔹 <code>{p}clearjobs</code> — Remove all waiting jobs.
🔹 <code>{p}canceljob ID</code> — Cancel one waiting job.
🔹 <code>{p}cancel</code> — Stop the running job. Waiting jobs stay queued.

━━━━━━━━━━━━━━━━━━━━
🖥️ SYSTEM
🔹 <code>{p}storage</code> — Inspect temporary storage.
🔹 <code>{p}ping</code> — Check Telegram latency.
🔹 <code>{p}status</code> — Show bot and system status.

       🥂 Cheers to a fresh year!
""".strip()


@app.on_message(filters.me & filters.command("help", prefixes=P))
async def cmd_help(_, msg: Message):
    result = await msg.edit(HELP_TEXT.format(p=P, version=VERSION))
    schedule_message_delete(result, delay=60)
