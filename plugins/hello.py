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
from plugins.splitter import *
from plugins.screenshot import *
from plugins.translate import *

P = Config.CMD_PREFIX

HELP_TEXT = """
<b>USERBOT COMMANDS</b>

<b>DOWNLOADING</b>
`{p}get` — Reply to a media message to download it and send it here
`{p}get <url>` — Download from a t.me link (channels, groups, topics)
`{p}batch <url> <end_id>` — Download a range of messages
`{p}compress` — Reply to a video to compress it automatically
`{p}split <minutes>` — Split the entire replied video into clips of that many minutes
`{p}screenshot` — Extract one screenshot from the middle of a replied video
`{p}screenshot 5|10|15|20` — Extract that many evenly spaced screenshots
`{p}screenshot 00:00:15` — Extract a frame at a specific timestamp
`{p}ren <url> <end_id>` — Forward messages from the linked message ID
`{p}renfull <url> <end_id>` — Forward messages with original source attribution
`{p}cancel` — Cancel an active operation

<b>CORE</b>
`{p}ping` — Telegram latency
`{p}id` — Chat/message/user ID
`{p}info [@user]` — User information
`{p}status` — Detailed system and bot resource report
`{p}live_status` — Live system monitor (refreshes every 5 seconds)
`{p}stop_status` — Stop the live system monitor
`{p}clear_storage` — Delete ALL contents inside temp/

<b>CHAT</b>
`{p}del` — Delete the replied-to message or a message range
`{p}save` — Save a message to Saved Messages
`{p}pin` — Pin the replied-to message
`{p}unpin` — Unpin the replied-to message

<b>TRANSLATION</b>
`{p}translate` — Reply to a message to translate it into English
`{p}translate ru` — Translate the replied message into Russian

<b>TOOLS</b>
`{p}tts <language> <text>` — Text to speech
""".strip()


@app.on_message(filters.me & filters.command("help", prefixes=P))
async def cmd_help(_, msg: Message):
    print(f"[DIAG] help handler executed; message_id={msg.id}; prefix={P!r}", flush=True)
    await msg.edit(HELP_TEXT.format(p=P))
