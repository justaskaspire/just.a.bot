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
from utils.progress import fmt_bytes, progress_cb


P = Config.CMD_PREFIX
TEMP = Path("temp")
TEMP.mkdir(exist_ok=True)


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
    if not ffmpeg:
        await client.send_message(
            dest,
            "❌ FFmpeg is not installed on this hosting environment. "
            "The compressor is ready in the code, but the host must provide FFmpeg."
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
        await client.send_message(
            dest,
            "❌ Not enough free disk space to safely process this video."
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

        set_phase(user_id, "compressing")
        await status.edit(
            "⚙️ Compressing video...\n"
            "Output: 640×360 | 23 FPS | CRF 26 | AAC 60 kbps | MP4\n"
            "You can send `.cancel` to stop."
        )

        # Fit the video inside 640×360 without stretching; pad with black bars if needed.
        process = await asyncio.create_subprocess_exec(
            ffmpeg, "-y", "-i", str(actual_input),
            "-map", "0:v:0", "-map", "0:a?",
            "-vf", "scale=640:360:force_original_aspect_ratio=decrease,pad=640:360:(ow-iw)/2:(oh-ih)/2,fps=23",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "60k", "-f", "mp4",
            "-movflags", "+faststart",
            "-progress", "pipe:1", "-nostats",
            str(output_path),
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
                    await status.edit(
                        "⚙️ Compressing video...\n"
                        f"Processed: {line.decode(errors='ignore').strip().split('=', 1)[-1]}\n"
                        "Output: 640×360 | 23 FPS | CRF 26 | AAC 60 kbps | MP4"
                    )
        return_code = await process.wait()
        if return_code != 0 or not output_path.exists() or output_path.stat().st_size == 0:
            raise RuntimeError("FFmpeg could not compress this video. It may use an unsupported codec.")

        compressed_size = output_path.stat().st_size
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
