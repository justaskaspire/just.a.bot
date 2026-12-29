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
🤖 JUSTABOT · {version}

🔵 <code>{p}dl</code> — Download videos, photos and other supported media from YouTube, Instagram and TikTok.
🔵 <code>{p}get</code> — Download media from a Telegram message or a linked Telegram message.
🔵 <code>{p}batch</code> — Download a range of Telegram messages.
🔵 <code>{p}ren</code> — Forward messages from a linked Telegram message ID.
🔵 <code>{p}renfull</code> — Forward messages with original source attribution.

🟣 <code>{p}info</code> — Display user information or basic details about replied-to media.
🟣 <code>{p}size</code> — Display the file size in MB.
🟣 <code>{p}ffprobe</code> — Show advanced video and audio technical information.

🟠 <code>{p}compress</code> — Standard video compression with download and encoding progress.
🟠 <code>{p}streamcompress</code> — Stream Telegram video into FFmpeg.
🟠 <code>{p}jobs</code> — View running, waiting and recent jobs.
🟠 <code>{p}pausejobs</code> — Finish the current job, then pause jobs.
🟠 <code>{p}startjobs</code> — Start or resume paused waiting jobs.
🟠 <code>{p}clearjobs</code> — Remove all waiting jobs.
🟠 <code>{p}canceljob ID</code> — Cancel one waiting job.
🟠 <code>{p}cut</code> — Extract a video section using start and end times.
🟠 <code>{p}split</code> — Split a video into clips of a specified duration.
🟠 <code>{p}screenshot</code> — Capture frames from a video.
🟠 <code>{p}extractaudio</code> — Extract audio from videos.

🟢 <code>{p}storage</code> — Inspect disk usage and temporary storage.
🟢 <code>{p}find &lt;query&gt;</code> — Search messages globally across your Telegram chats.
🟢 <code>{p}public &lt;query&gt;</code> — Search posts across public Telegram channels, including channels you have not joined. Hashtags are free; full-text searches use Telegram free allowance only.

⚪ <code>{p}ping</code> — Check Telegram latency.
⚪ <code>{p}status</code> — Display bot and system status.
⚪ <code>{p}id</code> — Retrieve Telegram IDs.
⚪ <code>{p}cancel</code> — Cancel the running job and pause the queue.
""".strip()


@app.on_message(filters.me & filters.command("help", prefixes=P))
async def cmd_help(_, msg: Message):
    result = await msg.edit(HELP_TEXT.format(p=P, version=VERSION))
    schedule_message_delete(result, delay=60)
