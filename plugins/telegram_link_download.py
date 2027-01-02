"""Create temporary HTTPS download links for replied-to Telegram media."""
import shutil
import time
from pathlib import Path

from pyrogram import filters
from pyrogram.types import Message

from bot import app
from config import Config
from download_server import DEFAULT_TTL, DOWNLOAD_DIR, make_download_url, register_download, server_ready
from utils.cancel_state import OperationCancelled, is_cancelled, start_phase
from utils.helpers import get_media_info, safe_filename, unique_path
from utils.jobs import jobs_job
from utils.message_cleanup import schedule_message_delete
from utils.progress import fmt_bytes, progress_cb

P = Config.CMD_PREFIX
MIN_FREE_BYTES = 150 * 1024 * 1024


@app.on_message(filters.me & filters.command("dl", prefixes=P))
@jobs_job("Telegram download link")
async def cmd_telegram_download(client, msg: Message):
    args = (msg.text or "").split(maxsplit=2)
    if len(args) > 1:
        from plugins.social_downloader import cmd_social_download
        await cmd_social_download.__wrapped__(client, msg)
        return

    source = msg.reply_to_message
    if source is None:
        await msg.edit(
            f"Reply to Telegram media with {P}dl, or use {P}dl <URL> "
            "for YouTube, Instagram or TikTok."
        )
        return
    if not server_ready():
        await msg.edit("❌ Download server is offline. Check InstaBox port 3000 and restart the bot.")
        return

    info = get_media_info(source)
    if not info:
        await msg.edit("❌ The replied message does not contain supported media or a file.")
        return

    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    filename = safe_filename(info["name"])
    expected_size = int(info.get("size") or 0)
    if expected_size > Config.MAX_DL_BYTES:
        await msg.edit(f"❌ File is {fmt_bytes(expected_size)}. Limit: {fmt_bytes(Config.MAX_DL_BYTES)}.")
        return

    free = shutil.disk_usage(DOWNLOAD_DIR).free
    if free < MIN_FREE_BYTES or (expected_size and expected_size + MIN_FREE_BYTES > free):
        await msg.edit(
            "❌ Not enough free storage.\n"
            f"Available: {fmt_bytes(free)}\nSafety reserve: {fmt_bytes(MIN_FREE_BYTES)}"
        )
        return

    output = unique_path(DOWNLOAD_DIR, filename)
    status = await msg.edit(f"📥 Downloading Telegram media\n📄 {filename}")
    user_id = client.me.id
    start_phase(user_id, "downloading")
    completed_path = None

    try:
        result = await client.download_media(
            source,
            file_name=str(output),
            progress=progress_cb,
            progress_args=(status, time.time(), [0.0], "Download", filename, user_id, client),
        )
        if is_cancelled(user_id):
            raise OperationCancelled()
        if not result:
            raise RuntimeError("Telegram returned no downloaded file.")
        completed_path = Path(result).resolve()
        if not completed_path.is_file() or completed_path.stat().st_size <= 0:
            raise RuntimeError("The downloaded file is missing or empty.")
        size = completed_path.stat().st_size
        if size > Config.MAX_DL_BYTES:
            raise RuntimeError(f"Downloaded file exceeds the {fmt_bytes(Config.MAX_DL_BYTES)} limit.")

        token = register_download(
            completed_path, filename, info.get("mime") or "application/octet-stream", DEFAULT_TTL
        )
        url = make_download_url(token)
        await status.edit(
            "📥 **Download ready**\n\n"
            f"📄 {filename[:100]}\n"
            f"📦 {fmt_bytes(size)}\n\n"
            f"🔗 [Download file]({url})\n\n"
            "⏳ Expires in 24 hours"
        )
    except OperationCancelled:
        await status.edit("🛑 Download cancelled.")
    except Exception as exc:
        await status.edit(f"❌ **Download failed**\n{str(exc)[:400]}")
    finally:
        if completed_path is None and output.exists():
            output.unlink(missing_ok=True)
        schedule_message_delete(status, delay=3 * 60 * 60)
