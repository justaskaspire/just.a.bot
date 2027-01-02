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
from plugins.telegram_link_download import *
from plugins.advanced_search import *
from plugins.delete_messages import *
from utils.jobs import *
from storage_manager import *
from utils.message_cleanup import schedule_message_delete

P = Config.CMD_PREFIX
VERSION = "v0.6.0"

HELP_TEXT = """
◈ <b>just.a.bot</b> · 2027
YOUR TELEGRAM WORKSPACE

A focused collection of tools
for media processing and Telegram.

━━━━━━━━━━━━━━━━━━

<b>01 / DOWNLOADS</b>
<code>{p}dl</code>  Telegram media link or social URL
<code>{p}sdl</code>  YouTube, Instagram and TikTok
<code>{p}get</code>  Download Telegram media
<code>{p}batch</code>  Download message ranges
<code>{p}ren</code>  Forward messages
<code>{p}renfull</code>  Forward with attribution

<b>02 / MEDIA TOOLS</b>
<code>{p}cp</code>  Compress video
<code>{p}sc</code>  Stream compression
<code>{p}cut</code>  Extract a video section
<code>{p}split</code>  Split video into clips
<code>{p}ss</code>  Capture video frames
<code>{p}extractaudio</code>  Extract audio

<b>03 / SEARCH & INFO</b>
<code>{p}find</code>  Search Telegram messages
<code>{p}info</code>  User or media information
<code>{p}inspect</code>  Inspect a message
<code>{p}id</code>  Telegram IDs
<code>{p}size</code>  File size
<code>{p}ffprobe</code>  Media details

<b>04 / CHAT CLEANUP</b>
<code>{p}del N</code>  Delete last N messages
<code>{p}del all</code>  Start delete-all confirmation\n<code>{p}del confirm</code>  Confirm deletion\n<code>{p}del cancel</code>  Cancel deletion

<b>05 / JOB CONTROL</b>
<code>{p}jobs</code>  Running and waiting jobs
<code>{p}pausejobs</code>  Pause the queue
<code>{p}startjobs</code>  Resume the queue
<code>{p}clearjobs</code>  Clear waiting jobs
<code>{p}canceljob</code>  Cancel a waiting job
<code>{p}cancel</code>  Stop the active job

<b>06 / SYSTEM</b>
<code>{p}ping</code>  Telegram latency
<code>{p}status</code>  System status
<code>{p}storage</code>  Storage dashboard
<code>{p}clear_storage</code>  Clear temporary files

━━━━━━━━━━━━━━━━━━

Prefix: <code>{p}</code>
Edition: <b>2027</b>
""".strip()


@app.on_message(filters.me & filters.command("help", prefixes=P))
async def cmd_help(_, msg: Message):
    result = await msg.edit(HELP_TEXT.format(p=P, version=VERSION))
    schedule_message_delete(result, delay=10)
