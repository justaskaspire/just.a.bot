"""Inspect Telegram messages and probe video files with FFprobe when available."""
import asyncio
import json
import shutil
import time
from datetime import timezone
from html import escape
from pathlib import Path

from pyrogram import filters
from pyrogram.enums import ParseMode
from pyrogram.types import Message

from bot import app
from config import Config

P = Config.CMD_PREFIX
TEMP = Path("temp")
TEMP.mkdir(exist_ok=True)

_MEDIA_FIELDS = (
    ("video", "Video", ("file_name", "file_size", "mime_type", "duration", "width", "height", "file_id", "file_unique_id")),
    ("photo", "Photo", ("file_size", "width", "height", "file_id", "file_unique_id")),
    ("document", "Document", ("file_name", "file_size", "mime_type", "file_id", "file_unique_id")),
    ("audio", "Audio", ("file_name", "file_size", "mime_type", "duration", "performer", "title", "file_id", "file_unique_id")),
    ("voice", "Voice message", ("file_size", "duration", "mime_type", "file_id", "file_unique_id")),
    ("video_note", "Video note", ("file_size", "duration", "length", "file_id", "file_unique_id")),
    ("animation", "Animation", ("file_name", "file_size", "mime_type", "duration", "width", "height", "file_id", "file_unique_id")),
    ("sticker", "Sticker", ("file_size", "width", "height", "emoji", "set_name", "is_animated", "is_video", "file_id", "file_unique_id")),
    ("contact", "Contact", ("phone_number", "first_name", "last_name", "user_id")),
    ("location", "Location", ("latitude", "longitude")),
    ("venue", "Venue", ("title", "address")),
)

VIDEO_EXTENSIONS = {
    ".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi",
    ".mpeg", ".mpg", ".ts", ".3gp", ".m2ts", ".ogv",
}


def _size(value):
    if value is None:
        return "Unavailable"
    value = int(value)
    if value < 1024:
        return f"{value} B"
    if value < 1024 ** 2:
        return f"{value / 1024:.2f} KB"
    if value < 1024 ** 3:
        return f"{value / 1024 ** 2:.2f} MB"
    return f"{value / 1024 ** 3:.2f} GB"


def _bitrate(value):
    try:
        rate = int(value)
    except (TypeError, ValueError):
        return None
    if rate >= 1_000_000:
        return f"{rate / 1_000_000:.2f} Mbps"
    return f"{rate / 1000:.1f} kbps"


def _rate(value):
    if not value or value in ("0/0", "N/A"):
        return None
    try:
        if "/" in str(value):
            numerator, denominator = value.split("/", 1)
            denominator = float(denominator)
            if denominator == 0:
                return None
            result = float(numerator) / denominator
        else:
            result = float(value)
        return f"{result:.3f}".rstrip("0").rstrip(".")
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _sender(message):
    user = message.from_user
    if user:
        name = " ".join(part for part in (user.first_name, user.last_name) if part) or "Unknown"
        return name, f"User ID: {user.id}" + (f" | @{user.username}" if user.username else "")
    chat = message.sender_chat
    if chat:
        return chat.title or "Channel sender", f"Sender chat ID: {chat.id}"
    return "Hidden / unavailable", "Telegram did not expose sender details"


def _forward_source(message):
    if message.forward_from:
        user = message.forward_from
        name = " ".join(part for part in (user.first_name, user.last_name) if part) or "User"
        return f"{name} (ID: {user.id})" + (f" | @{user.username}" if user.username else "")
    if message.forward_from_chat:
        chat = message.forward_from_chat
        return f"{chat.title or 'Chat'} (ID: {chat.id})"
    if message.forward_sender_name:
        return f"Hidden sender: {message.forward_sender_name}"
    if message.forward_date:
        return "Original sender details hidden by Telegram"
    return "No (not marked as forwarded)"


def _message_link(message):
    try:
        link = message.link
        if link:
            return link
    except Exception:
        pass
    username = getattr(message.chat, "username", None)
    if username:
        return f"https://t.me/{username}/{message.id}"
    return None


def _media_object(message):
    for attr, label, fields in _MEDIA_FIELDS:
        obj = getattr(message, attr, None)
        if obj is not None:
            return attr, label, obj, fields
    return None, None, None, ()


def _media_block(message):
    attr, label, obj, fields = _media_object(message)
    if obj is None:
        return ["<b>📎 MEDIA</b>", "No attached media object detected"]
    lines = [f"<b>📎 MEDIA — {escape(label)}</b>"]
    for field in fields:
        raw = getattr(obj, field, None)
        if raw is None or raw == "":
            continue
        display = "Size" if field == "file_size" else field.replace("_", " ").title()
        if field == "file_size":
            raw = _size(raw)
        elif field in ("file_id", "file_unique_id"):
            raw = str(raw)
            if len(raw) > 90:
                raw = raw[:87] + "..."
        lines.append(f"{escape(display)}: {escape(str(raw))}")
    return lines


def _is_video(message, attr, obj):
    if attr in ("video", "video_note", "animation"):
        return True
    if attr == "document":
        mime = (getattr(obj, "mime_type", None) or "").lower()
        name = getattr(obj, "file_name", None) or ""
        return mime.startswith("video/") or Path(name).suffix.lower() in VIDEO_EXTENSIONS
    return False


def _text_block(message):
    text = message.text or message.caption or ""
    if not text:
        return ["<b>📝 TEXT</b>", "No text or caption"]
    words = len(text.split())
    lines = len(text.splitlines()) or 1
    preview = text if len(text) <= 900 else text[:900] + "… [truncated]"
    entities = message.entities or message.caption_entities or []
    links = []
    for entity in entities:
        url = getattr(entity, "url", None)
        if url:
            links.append(url)
        elif str(getattr(entity, "type", "")).lower().endswith("url"):
            links.append(text[entity.offset:entity.offset + entity.length])
    result = [
        "<b>📝 TEXT / CAPTION</b>",
        f"Characters: {len(text)} | Words: {words} | Lines: {lines}",
        f"Links: {len(links)}",
        f"<pre>{escape(preview)}</pre>",
    ]
    for link in links[:5]:
        result.append(f"• {escape(link[:180])}")
    if len(links) > 5:
        result.append(f"… and {len(links) - 5} more")
    return result


async def _ffprobe_video(client, target, obj, attr, work_dir):
    """Download a video temporarily and return useful FFprobe stream/container metadata."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return ["<b>🎞 ADVANCED VIDEO DETAILS</b>", "FFprobe is not installed on this host."]

    expected_size = int(getattr(obj, "file_size", 0) or 0)
    max_size = int(getattr(Config, "MAX_DL_BYTES", 0) or 0)
    if expected_size and max_size and expected_size > max_size:
        return [
            "<b>🎞 ADVANCED VIDEO DETAILS</b>",
            f"Skipped: file exceeds the configured download limit ({_size(max_size)}).",
        ]

    free_disk = shutil.disk_usage(str(TEMP)).free
    reserve = 30 * 1024 * 1024
    required = expected_size + reserve if expected_size else 100 * 1024 * 1024
    if free_disk < required:
        return [
            "<b>🎞 ADVANCED VIDEO DETAILS</b>",
            "Skipped: not enough free temporary storage to safely inspect this video.",
        ]

    filename = getattr(obj, "file_name", None) or f"video_{target.id}.bin"
    suffix = Path(filename).suffix.lower()
    if suffix not in VIDEO_EXTENSIONS:
        suffix = ".mp4"
    local_path = work_dir / f"source{suffix}"

    try:
        downloaded = await client.download_media(target, file_name=str(local_path))
        if not downloaded:
            raise RuntimeError("Telegram did not provide a downloadable media file.")
        local_path = Path(downloaded)
        if not local_path.exists() or local_path.stat().st_size == 0:
            raise RuntimeError("Downloaded file was empty.")
        actual_size = local_path.stat().st_size
        if max_size and actual_size > max_size:
            raise RuntimeError(f"Downloaded file exceeds the configured limit ({_size(max_size)}).")

        proc = await asyncio.create_subprocess_exec(
            ffprobe, "-v", "error",
            "-show_entries",
            "format=format_name,duration,size,bit_rate:"
            "stream=index,codec_type,codec_name,profile,width,height,"
            "avg_frame_rate,r_frame_rate,bit_rate,pix_fmt,sample_aspect_ratio,"
            "display_aspect_ratio,sample_rate,channels,channel_layout",
            "-of", "json",
            str(local_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=45)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise RuntimeError("FFprobe timed out after 45 seconds.")

        if proc.returncode != 0:
            detail = stderr.decode(errors="replace").strip()
            raise RuntimeError(detail[:180] or "FFprobe could not read this file.")

        data = json.loads(stdout.decode("utf-8", errors="replace"))
        fmt = data.get("format") or {}
        streams = data.get("streams") or []
        video = next((s for s in streams if s.get("codec_type") == "video"), None)
        audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
        if not video:
            raise RuntimeError("No video stream was detected.")

        lines = ["<b>🎞 ADVANCED VIDEO DETAILS (FFPROBE)</b>"]
        container = fmt.get("format_name")
        if container:
            lines.append(f"Container: {escape(str(container))}")
        duration = fmt.get("duration")
        try:
            if duration is not None:
                seconds = float(duration)
                mins, secs = divmod(int(seconds), 60)
                hours, mins = divmod(mins, 60)
                duration_text = f"{hours:02d}:{mins:02d}:{secs:02d}" if hours else f"{mins:02d}:{secs:02d}"
                lines.append(f"Exact duration: {duration_text} ({seconds:.3f}s)")
        except (TypeError, ValueError):
            pass

        for key, label in (
            ("codec_name", "Video codec"),
            ("profile", "Profile"),
            ("pix_fmt", "Pixel format"),
            ("width", "Width"),
            ("height", "Height"),
            ("display_aspect_ratio", "Aspect ratio"),
        ):
            value = video.get(key)
            if value not in (None, ""):
                lines.append(f"{label}: {escape(str(value))}")

        fps = _rate(video.get("avg_frame_rate")) or _rate(video.get("r_frame_rate"))
        if fps:
            lines.append(f"Frame rate: {escape(fps)} FPS")
        if video.get("bit_rate"):
            lines.append(f"Video bitrate: {_bitrate(video['bit_rate'])}")
        if audio:
            audio_parts = []
            if audio.get("codec_name"):
                audio_parts.append(str(audio["codec_name"]))
            if audio.get("sample_rate"):
                audio_parts.append(f"{audio['sample_rate']} Hz")
            if audio.get("channels"):
                audio_parts.append(f"{audio['channels']} ch")
            if audio.get("channel_layout"):
                audio_parts.append(str(audio["channel_layout"]))
            if audio_parts:
                lines.append(f"Audio: {escape(' · '.join(audio_parts))}")
            if audio.get("bit_rate"):
                lines.append(f"Audio bitrate: {_bitrate(audio['bit_rate'])}")
        else:
            lines.append("Audio: No audio stream")

        if fmt.get("bit_rate"):
            lines.append(f"Overall bitrate: {_bitrate(fmt['bit_rate'])}")
        if fmt.get("size"):
            lines.append(f"Probed file size: {_size(int(fmt['size']))}")
        lines.append("Source downloaded temporarily; deleted after inspection.")
        return lines
    except Exception as exc:
        return [
            "<b>🎞 ADVANCED VIDEO DETAILS (FFPROBE)</b>",
            f"Could not inspect video: {escape(str(exc)[:220])}",
        ]


async def inspect_message(client, msg: Message):
    target = msg.reply_to_message
    if not target:
        await msg.edit(f"Reply to any Telegram message with <code>{escape(P)}inspect</code>.")
        return

    sender_name, sender_detail = _sender(target)
    chat = target.chat
    chat_type = getattr(chat.type, "value", str(chat.type)).replace("_", " ").title()
    date = target.date.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC") if target.date else "Unavailable"
    link = _message_link(target)
    attr, label, obj, _ = _media_object(target)

    lines = [
        "<b>🔍 MESSAGE INSPECTOR</b>",
        "",
        "<b>👤 SENDER</b>",
        escape(sender_name),
        escape(sender_detail),
        "",
        "<b>💬 CHAT</b>",
        f"Name: {escape(chat.title or chat.first_name or chat.username or 'Private chat')}",
        f"Type: {escape(chat_type)}",
        f"Chat ID: <code>{chat.id}</code>",
        f"Message ID: <code>{target.id}</code>",
        f"Date: {escape(date)}",
        f"Forwarded: {escape(_forward_source(target))}",
    ]
    if link:
        lines.append(f'Link: <a href="{escape(link, quote=True)}">Open message</a>')
    lines.extend(["", *_media_block(target), "", *_text_block(target)])

    if obj is not None and _is_video(target, attr, obj):
        status = await msg.edit(
            "\n".join(lines + ["", "⏳ Downloading video temporarily for advanced FFprobe analysis…"]),
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
        work_dir = TEMP / f"inspect_{msg.id}"
        work_dir.mkdir(parents=True, exist_ok=True)
        try:
            advanced = await _ffprobe_video(client, target, obj, attr, work_dir)
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)
        lines.extend(["", *advanced])

    await msg.edit("\n".join(lines), parse_mode=ParseMode.HTML, disable_web_page_preview=True)


@app.on_message(filters.me & filters.command(["inspect", "msginfo"], prefixes=P))
async def cmd_inspect_message(client, msg: Message):
    await inspect_message(client, msg)
