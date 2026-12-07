"""Trim a replied-to video with FFmpeg."""
import asyncio
import math
import re
import shutil
import time
from pathlib import Path

import psutil
from pyrogram import filters
from pyrogram.types import Message

from bot import app
from config import Config
from utils.cancel_state import (
    OperationCancelled, clear, is_cancelled, set_phase, start_phase,
)
from utils.helpers import get_media_info, safe_filename
from utils.progress import fmt_bytes, progress_cb

P = Config.CMD_PREFIX
TEMP = Path("temp")
TEMP.mkdir(exist_ok=True)
VIDEO_EXTENSIONS = {".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".mpeg", ".mpg", ".ts"}


def _seconds(value: str) -> float:
    value = value.strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", value):
        result = float(value)
    else:
        parts = value.split(":")
        if len(parts) not in (2, 3) or not all(re.fullmatch(r"\d+(?:\.\d+)?", p) for p in parts):
            raise ValueError("Use seconds, MM:SS, or HH:MM:SS.")
        nums = [float(part) for part in parts]
        if any(part >= 60 for part in nums[1:]):
            raise ValueError("Minutes and seconds must be below 60.")
        result = nums[-1] + nums[-2] * 60
        if len(nums) == 3:
            result += nums[0] * 3600
    if not math.isfinite(result) or result < 0:
        raise ValueError("Timestamp must be a non-negative time.")
    return result


async def _probe_duration(ffprobe: str, path: Path) -> float:
    proc = await asyncio.create_subprocess_exec(
        ffprobe, "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=60)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError("FFprobe timed out while reading video duration.")
    if proc.returncode != 0:
        raise RuntimeError("Could not read the video duration.")
    try:
        duration = float(stdout.decode().strip())
    except (TypeError, ValueError):
        raise RuntimeError("Could not detect a valid video duration.")
    if not math.isfinite(duration) or duration <= 0:
        raise RuntimeError("The video has no valid duration.")
    return duration


@app.on_message(filters.me & filters.command("trim", prefixes=P))
async def cmd_trim(client, msg: Message):
    args = (msg.text or "").split()
    exact = len(args) >= 2 and args[1].lower() == "exact"
    values = args[2:] if exact else args[1:]
    if len(values) != 2:
        await msg.edit(
            f"✂️ **VIDEO TRIM**\n"
            f"Reply to a video with `{P}trim <start> <end>`.\n"
            f"Example: `{P}trim 00:01:20 00:02:30`\n"
            f"Use `{P}trim exact <start> <end>` for frame-accurate re-encoding."
        )
        return
    try:
        start = _seconds(values[0])
        end = _seconds(values[1])
    except ValueError as exc:
        await msg.edit(f"❌ {exc}")
        return
    if end <= start:
        await msg.edit("❌ End time must be greater than start time.")
        return

    source = msg.reply_to_message
    if not source:
        await msg.edit(f"Reply to a video with `{P}trim <start> <end>`.")
        return
    media = get_media_info(source)
    if not media:
        await msg.edit("❌ The replied message does not contain a video.")
        return
    mime = (media.get("mime") or "").lower()
    suffix = Path(media.get("name") or "").suffix.lower()
    is_video = media.get("type") in ("video", "video_note", "animation")
    is_document_video = media.get("type") == "document" and (
        mime.startswith("video/") or suffix in VIDEO_EXTENSIONS
    )
    if not (is_video or is_document_video):
        await msg.edit("❌ Please reply to a video or a video file.")
        return

    size = int(media.get("size") or 0)
    if size and size > Config.MAX_DL_BYTES:
        await msg.edit(f"❌ Video exceeds the configured download limit ({fmt_bytes(Config.MAX_DL_BYTES)}).")
        return
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        await msg.edit("❌ FFmpeg and FFprobe are required but were not found on this host.")
        return

    user_id = client.me.id
    work_dir = TEMP / f"trim_{msg.id}"
    input_suffix = suffix if re.fullmatch(r"\.[a-zA-Z0-9]{1,8}", suffix or "") else ".bin"
    input_path = work_dir / f"source{input_suffix}"
    output_path = work_dir / "trimmed.mp4"
    work_dir.mkdir(parents=True, exist_ok=True)
    status = await msg.edit("⬇️ Downloading video for trimming...")
    process = None

    try:
        free_disk = psutil.disk_usage(str(TEMP)).free
        required = max(150 * 1024 * 1024, int(size * 1.5)) if size else 150 * 1024 * 1024
        if free_disk < required:
            raise RuntimeError("Not enough free disk space to safely trim this video.")

        start_phase(user_id, "downloading")
        t0, last = time.time(), [0.0]
        downloaded = await client.download_media(
            source, file_name=str(input_path), progress=progress_cb,
            progress_args=(status, t0, last, "Download", "Original video", user_id),
        )
        if not downloaded:
            raise RuntimeError("Telegram did not return a downloaded video.")
        input_path = Path(downloaded)
        if is_cancelled(user_id):
            raise OperationCancelled()

        duration = await _probe_duration(ffprobe, input_path)
        if start >= duration or end > duration + 0.25:
            raise RuntimeError(f"Requested range exceeds video duration ({duration:.2f} seconds).")

        clip_duration = end - start
        set_phase(user_id, "trimming")
        mode = "accurate re-encode" if exact else "fast stream copy (keyframe-aligned)"
        await status.edit(
            f"✂️ Trimming video...\nStart: {values[0]}\nEnd: {values[1]}\n"
            f"Duration: {clip_duration:.2f}s\nMode: {mode}\nSend `.cancel` to stop."
        )

        command = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-ss", str(start), "-i", str(input_path), "-t", str(clip_duration),
            "-map", "0:v:0", "-map", "0:a?",
        ]
        if exact:
            command += [
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
            ]
        else:
            command += ["-c", "copy", "-avoid_negative_ts", "make_zero"]
        command += [
            "-movflags", "+faststart", "-f", "mp4",
            "-progress", "pipe:1", "-nostats", str(output_path),
        ]
        process = await asyncio.create_subprocess_exec(
            *command, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )

        last_edit = 0.0
        while True:
            line = await process.stdout.readline()
            if not line:
                break
            if is_cancelled(user_id):
                process.terminate()
                await process.wait()
                raise OperationCancelled()
            if line.startswith(b"out_time_ms="):
                now = time.time()
                if now - last_edit >= 5:
                    last_edit = now
                    try:
                        processed_us = int(line.decode(errors="ignore").split("=", 1)[1].strip() or 0)
                    except (ValueError, IndexError):
                        processed_us = 0
                    pct = min(100.0, processed_us / max(clip_duration * 1_000_000, 1) * 100)
                    await status.edit(f"✂️ Trimming video...\nProgress: {pct:.1f}%\nMode: {mode}\nSend `.cancel` to stop.")

        return_code = await process.wait()
        if return_code != 0 or not output_path.exists() or output_path.stat().st_size == 0:
            raise RuntimeError(
                "FFmpeg could not create the trimmed MP4. Try `.trim exact <start> <end>` "
                "if stream-copy mode is incompatible with this file."
            )

        set_phase(user_id, "uploading")
        await status.edit("⬆️ Uploading trimmed video...")
        await client.send_video(
            msg.chat.id, str(output_path),
            caption=(
                f"✂️ **Trim complete**\n"
                f"Range: {values[0]} – {values[1]}\n"
                f"Mode: {mode}\n"
                f"Size: {fmt_bytes(output_path.stat().st_size)}"
            ),
            supports_streaming=True,
        )
        await status.delete()

    except OperationCancelled:
        if process and process.returncode is None:
            process.terminate()
            await process.wait()
        try:
            await status.edit("🛑 Video trimming cancelled.")
            await asyncio.sleep(3)
            await status.delete()
        except Exception:
            pass
    except Exception as exc:
        try:
            await status.edit(f"❌ Trim failed: `{str(exc)[:800]}`")
        except Exception:
            pass
    finally:
        clear(user_id)
        shutil.rmtree(work_dir, ignore_errors=True)
