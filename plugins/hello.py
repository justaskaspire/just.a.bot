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

P = Config.CMD_PREFIX

# ── .help ─────────────────────────────────────────────────────────────────────
HELP_TEXT = """
<b>USERBOT  COMMANDS</b>

<b>DOWNLOADING</b>
`{p}get` — Reply to a media message to download it and send it here
`{p}get <url>` — Download from a t.me link (channels, groups, topics)
`{p}batch <url> <end_id>` — Download a range of messages
`{p}compress` — Reply to a video to compress it automatically
`{p}split <minutes>` — Split the entire replied video into clips of that many minutes
`{p}ren <url> <end_id>` — Forward messages from the linked message ID through end_id
`{p}renfull <url> <end_id>` — Forward messages INCLUDING the original source attribution
`{p}cancel` — Cancel an active operation

<b>CORE</b>
`{p}ping` — Latency
`{p}id` — Chat/message/user ID
`{p}info [@user]` — User information
`{p}status` — VPS statistics
`{p}clear_storage` — Delete stale temporary files (older than 24 hours)

<b>CHAT</b>
`{p}del` — Delete the replied-to message or a message range
`{p}save` — Save a message to Saved Messages
`{p}pin` — Pin the replied-to message
`{p}unpin` — Unpin the replied-to message

<b>TOOLS</b>
`{p}tts <language> <text>` — Text to speech
""".strip()


@app.on_message(filters.me & filters.command("help", prefixes=P))
async def cmd_help(_, msg: Message):
    await msg.edit(HELP_TEXT.format(p=P))
