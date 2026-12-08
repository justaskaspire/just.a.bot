"""Simple automatic video compression using the system FFmpeg executable."""
import asyncio
import os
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
from utils.helpers import get_media_info
from utils.progress import fmt_bytes, progress_cb, make_bar


P = Config.CMD_PREFIX
TEMP = Path("temp")
TEMP.mkdir(exist_ok=True)


async def _probe_duration(ffprobe: str, path: Path) -> float:
    proc = await asyncio.create_subprocess_exec(
        ffprobe, "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError("FFprobe timed out while reading the video duration.")
    try:
        duration = float(stdout.decode().strip())
    except (TypeError, ValueError):
        raise RuntimeError("Could not determine the video duration for progress reporting.")
    if duration <= 0:
        raise RuntimeError("The video has no valid duration.")
    return duration


@app.on_message(filters.me & filters.command("compress", prefixes=P))
async def cmd_compress(client, msg: Message):
    source = msg.reply_to_message
    dest = msg.chat.id
    await msg.delete()

    if not source:
        note = await client.send_message(
            dest, f"Reply to a video with `{P}compress`."
        )
        await asyncio.sleep(7)
        await note.delete()
        return

    media = get_media_info(source)
    if not media or media.get("type") not in ("video", "video_note", "animation", "document"):
        note = await client.send_message(dest, "Please reply to a video file.")
        await asyncio.sleep(7)
        await note.delete()
        return

    if media.get("type") == "document":
        mime = media.get("mime", "") or ""
        if not mime.startswith("video/"):
            note = await client.send_message(dest, "The replied file is not a recognized video.")
            await asyncio.sleep(7)
            await note.delete()
            return

    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        await client.send_message(
            dest,
            "❌ FFmpeg and FFprobe are required but were not found on this hosting environment."
        )
        return

    size = int(media.get("size") or 0)
    if size and size > Config.MAX_DL_BYTES:
        await client.send_message(
            dest,
            f"❌ Video exceeds the configured download limit ({fmt_bytes(Config.MAX_DL_BYTES)})."
        )
        return

    # Keep a safety margin because the original and compressed copy coexist temporarily.
    free_disk = psutil.disk_usage(str(TEMP)).free
    required = max(100 * 1024 * 1024, int(size * 1.5))
    if size and free_disk < required:
        video_size_mb = size / (1024 ** 2) if size else None
        size_detail = (
            f"\n📹 Video size: {video_size_mb:.2f} MB"
            if video_size_mb is not None
            else "\n📹 Video size: Unavailable"
        )
        await client.send_message(
            dest,
            "❌ Not enough free disk space to safely process this video."
            + size_detail
        )
        return

    user_id = client.me.id
    work_dir = TEMP / f"compress_{msg.id}"
    work_dir.mkdir(parents=True, exist_ok=True)
    input_suffix = Path(media.get("name") or "").suffix or ".bin"
    input_path = work_dir / f"original{input_suffix}"
    output_path = work_dir / "compressed.mp4"
    status = await client.send_message(dest, "⬇️ Downloading video...")
    start_phase(user_id, "downloading")
    t0 = time.time()
    last = [0.0]
    process = None

    try:
        downloaded = await client.download_media(
            source,
            file_name=str(input_path),
            progress=progress_cb,
            progress_args=(status, t0, last, "Download", "Original video", user_id),
        )
        if not downloaded:
            raise RuntimeError("Telegram did not return a downloaded file.")
        if is_cancelled(user_id):
            raise OperationCancelled()

        actual_input = Path(downloaded)
        actual_size = actual_input.stat().st_size
        if actual_size == 0:
            raise RuntimeError("Downloaded video is empty.")

        duration = await _probe_duration(ffprobe, actual_input)

        set_phase(user_id, "compressing")
        await status.edit(
            "⚙️ Compressing video...\n"
            f"{make_bar(0)} **0.0%**\n"
            "Output: 640×360 | 23 FPS | 225 kbps video | AAC 60 kbps | MP4\n"
            "You can send `.cancel` to stop."
        )

        # Two-pass average-bitrate encoding targets a predictable file size.
        # 225 kbps video + 60 kbps audio is approximately 2.4 MB for a 68-second clip.
        pass_log = work_dir / "ffmpeg2pass"
        video_filter = "scale=640:360:force_original_aspect_ratio=decrease,pad=640:360:(ow-iw)/2:(oh-ih)/2,fps=23"

        for encode_pass in (1, 2):
            args = [
                ffmpeg, "-y", "-i", str(actual_input),
                "-map", "0:v:0",
                "-vf", video_filter,
                "-c:v", "libx264", "-preset", "veryfast",
                "-b:v", "225k", "-pix_fmt", "yuv420p",
                "-pass", str(encode_pass), "-passlogfile", str(pass_log),
            ]
            args += ["-progress", "pipe:1", "-nostats"]
            if encode_pass == 1:
                args += ["-an", "-f", "null", os.devnull]
            else:
                args += [
                    "-map", "0:a:0?", "-c:a", "aac", "-b:a", "60k",
                    "-f", "mp4", "-movflags", "+faststart", str(output_path),
                ]

            process = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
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
                    if now - last_edit >= 6:
                        last_edit = now
                        elapsed_us = int(line.decode(errors="ignore").strip().split("=", 1)[-1] or 0)
                        pass_progress = min(99.9, max(0.0, elapsed_us / max(duration * 1_000_000, 1) * 100))
                        overall_progress = (encode_pass - 1) * 50 + pass_progress * 0.5
                        await status.edit(
                            "⚙️ Compressing video (2-pass)...\n"
                            f"{make_bar(overall_progress)} **{overall_progress:.1f}%**\n"
                            "Output: 640×360 | 23 FPS | 225 kbps video | AAC 60 kbps | MP4\n"
                            "Send `.cancel` to stop."
                        )
            return_code = await process.wait()
            if return_code != 0:
                raise RuntimeError(f"FFmpeg encoding pass {encode_pass} failed.")

        if not output_path.exists() or output_path.stat().st_size == 0:
            raise RuntimeError("FFmpeg did not create a valid compressed video.")

        compressed_size = output_path.stat().st_size
        await status.edit(f"⚙️ Compression complete\n{make_bar(100)} **100.0%**")
        set_phase(user_id, "uploading")
        await status.edit(
            "⬆️ Uploading compressed video...\n"
            f"Original: {fmt_bytes(actual_size)}\n"
            f"Compressed: {fmt_bytes(compressed_size)}"
        )
        await client.send_video(
            dest,
            str(output_path),
            caption=(
                "✅ **Compression complete**\n"
                f"Original: `{fmt_bytes(actual_size)}`\n"
                f"Compressed: `{fmt_bytes(compressed_size)}`"
            ),
            supports_streaming=True,
            progress=progress_cb,
            progress_args=(status, time.time(), [0.0], "Upload", "Compressed video", user_id),
        )
        await status.delete()

    except OperationCancelled:
        if process and process.returncode is None:
            process.terminate()
            await process.wait()
        await status.edit("🛑 Compression cancelled.")
        await asyncio.sleep(3)
        await status.delete()
    except Exception as e:
        try:
            await status.edit(f"❌ Compression failed: `{e}`")
        except Exception:
            pass
    finally:
        clear(user_id)
        shutil.rmtree(work_dir, ignore_errors=True)
