from pyrogram import filters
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
from plugins.audio_extractor import *
from plugins.splitter import *
from plugins.screenshot import *
from plugins.cut import *
from plugins.translate import *
from plugins.message_info import *
from plugins.ffprobe import *
from plugins.social_downloader import *
from plugins.ai import *

P = Config.CMD_PREFIX

HELP_TEXT = """
<b>USERBOT COMMANDS</b>

<b>DOWNLOADING & MEDIA</b>
<code>{p}get</code> — Reply to a media message to download it and send it here
<code>{p}get &lt;url&gt;</code> — Download from a t.me link (channels, groups, topics)
<code>{p}batch &lt;url&gt; &lt;end_id&gt;</code> — Download a range of messages
<code>{p}dl &lt;url&gt;</code> — Download YouTube, Instagram or TikTok video (max 720p)
<code>{p}dl &lt;url&gt; audio</code> — Download MP3 audio from a supported link
<code>{p}dl &lt;Instagram/TikTok url&gt; photo</code> — Download up to 10 photos from a post/carousel
<code>{p}compress</code> — Reply to a video to compress it (live size/time progress)
<code>{p}extractaudio [mp3|m4a|wav|aac|flac]</code> — Extract audio from a replied video (default: MP3)
<code>{p}cut &lt;start&gt; &lt;end&gt;</code> — Reply to a video to extract a section (fast, no re-encoding)
<code>{p}split &lt;minutes&gt;</code> — Split the entire replied video into clips of that many minutes
<code>{p}screenshot</code> — Extract one screenshot from the middle of a replied video
<code>{p}screenshot 5|10|15|20</code> — Extract that many evenly spaced screenshots
<code>{p}screenshot 00:00:15</code> — Extract a frame at a specific timestamp
<code>{p}ren &lt;url&gt; &lt;end_id&gt;</code> — Forward messages from the linked message ID
<code>{p}renfull &lt;url&gt; &lt;end_id&gt;</code> — Forward messages with original source attribution
<code>{p}cancel</code> — Cancel an active operation

<b>CORE</b>
<code>{p}ping</code> — Telegram latency
<code>{p}id</code> — Chat/message/user ID
<code>{p}info [@user]</code> — User information; reply to a message for basic message/media details
<code>{p}size</code> — Reply to media to show file size in MB only
<code>{p}ffprobe</code> — Reply to a video for advanced FFprobe video/audio metadata
<code>{p}status</code> — Detailed system and bot resource report
<code>{p}clear_storage</code> — Delete ALL contents inside temp/

<b>AI</b>
<code>{p}ai &lt;question&gt;</code> — Ask Google Gemini a text question
<code>{p}ai</code> — Reply to text, a photo, video, audio or supported document for automatic analysis
<code>{p}ai &lt;question&gt;</code> — Add a question when replying to or sending supported media

<b>CHAT</b>
<code>{p}del</code> — Delete the replied-to message or a message range

<b>TRANSLATION</b>
<code>{p}translate</code> — Translate a replied message into English
<code>{p}translate ru</code> — Translate the replied message into Russian

<b>TOOLS</b>
<code>{p}tts &lt;language&gt; &lt;text&gt;</code> — Text to speech
""".strip()


@app.on_message(filters.me & filters.command("help", prefixes=P))
async def cmd_help(_, msg: Message):
    print(f"[DIAG] help handler executed; message_id={msg.id}; prefix={P!r}", flush=True)
    await msg.edit(HELP_TEXT.format(p=P))
