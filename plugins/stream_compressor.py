"""Streaming-input video compression (separate from the original .compress)."""
import asyncio
import shutil
import time
from pathlib import Path

import psutil
from pyrogram import filters
from pyrogram.types import Message

from bot import app
from utils.ffmpeg_runner import stop_process
from utils.resource_monitor import storage_headroom_bytes
from config import Config
from utils.jobs import jobs_job
from utils.helpers import get_media_info
from utils.cancel_state import OperationCancelled, clear, is_cancelled, set_phase, start_phase
from utils.progress import fmt_bytes, fmt_eta, make_bar, progress_cb, safe_edit
from utils.status import get_status

P = Config.CMD_PREFIX


def _delete_later(message, delay=7):
    async def _cleanup():
        await asyncio.sleep(delay)
        try:
            await message.delete()
        except Exception:
            pass
    asyncio.create_task(_cleanup())
TEMP = Path("temp")
TEMP.mkdir(exist_ok=True)
RESERVE_BYTES = 150 * 1024 * 1024


def _status(progress, elapsed, output_size, downloaded, total):
    eta = elapsed * (100 - progress) / progress if progress > 0 else 0
    total_text = fmt_bytes(total) if total else "unknown"
    return (
        "🌊 **Streaming compression**\n"
        f"{make_bar(progress)} **{progress:.1f}%**\n\n"
        f"⬇️ Streamed: {fmt_bytes(downloaded)} / {total_text}\n"
        f"📦 Output: {fmt_bytes(output_size)}\n"
        f"⏱️ Elapsed: {fmt_eta(elapsed)}\n"
        f"⏳ ETA: ~{fmt_eta(eta)}\n\n"
        "🎬 Max 640×640 · aspect ratio preserved · no upscaling · 23 FPS · H.264 CRF 26\n"
        "🔊 AAC 60 kbps\n"
        f"Send `{P}cancel` to stop."
    )


@app.on_message(filters.me & filters.command("streamcompress", prefixes=P))
@jobs_job("Streaming compression")
async def cmd_streamcompress(client, msg: Message):
    source = msg.reply_to_message
    dest = msg.chat.id
    await msg.delete()

    if not source:
        note = await client.send_message(dest, f"Reply to a video with `{P}streamcompress`.")
        _delete_later(note, 7)
        return

    media = get_media_info(source)
    if not media or media.get("type") not in ("video", "video_note", "animation", "document"):
        await client.send_message(dest, "❌ Please reply to a video message.")
        return
    if media.get("type") == "document" and not (media.get("mime") or "").startswith("video/"):
        await client.send_message(dest, "❌ The replied document is not recognized as a video.")
        return

    total = int(media.get("size") or 0)
    if total and total > Config.MAX_DL_BYTES:
        await client.send_message(dest, f"❌ Video exceeds the configured limit ({fmt_bytes(Config.MAX_DL_BYTES)}).")
        return

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        await client.send_message(dest, "❌ FFmpeg was not found on this host.")
        return

    # Input is streamed from Telegram; only the encoded output needs local disk.
    free_disk = storage_headroom_bytes()
    required_start = (total if total else 0) + RESERVE_BYTES + 50 * 1024 * 1024
    if free_disk < required_start:
        await client.send_message(
            dest,
            "❌ Not enough free disk space for a safe output file. "
            f"Keep at least {fmt_bytes(RESERVE_BYTES + 50 * 1024 * 1024)} free."
        )
        return

    user_id = client.me.id
    work_dir = TEMP / f"streamcompress_{msg.id}"
    work_dir.mkdir(parents=True, exist_ok=True)
    output_path = work_dir / "stream-compressed.mp4"
    input_path = work_dir / "streamed-input.mp4"
    status_ui = get_status(msg)
    if status_ui:
        status = status_ui.message
        await status_ui.update("📡 Connecting", "Opening the Telegram media stream.")
    else:
        status = await client.send_message(dest, "🌊 Connecting to Telegram media stream...")
    process = None
    producer = None
    downloaded = 0
    started = time.monotonic()
    duration = float(getattr(source.video, "duration", 0) if source.video else getattr(source.video_note, "duration", 0) if source.video_note else getattr(source.animation, "duration", 0) if source.animation else 0)

    try:
        start_phase(user_id, "downloading")
        args = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-i", "pipe:0",
            "-map", "0:v:0", "-vf",
            "scale=w='min(640,iw)':h='min(640,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2,fps=23",
            "-threads", "1", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
            "-pix_fmt", "yuv420p", "-map", "0:a:0?", "-c:a", "aac", "-b:a", "60k",
            "-f", "mp4", "-movflags", "+faststart",
            "-progress", "pipe:1", "-nostats", str(output_path),
        ]
        process = await asyncio.create_subprocess_exec(
            *args, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )

        async def feed_telegram_stream():
            nonlocal downloaded
            pipe_open = True
            last_storage_check = 0
            try:
                # Cache the incoming stream once. If FFmpeg needs a seekable MP4,
                # retry from this cache instead of downloading the media again.
                with input_path.open("wb") as cached:
                    async for chunk in client.stream_media(source):
                        if is_cancelled(user_id):
                            raise OperationCancelled()
                        cached.write(chunk)
                        downloaded += len(chunk)
                        if downloaded - last_storage_check >= 8 * 1024 * 1024:
                            last_storage_check = downloaded
                            if storage_headroom_bytes() < RESERVE_BYTES + 50 * 1024 * 1024:
                                raise RuntimeError("Storage safety reserve reached while caching the incoming stream.")
                        if pipe_open:
                            try:
                                process.stdin.write(chunk)
                                await process.stdin.drain()
                            except (BrokenPipeError, ConnectionResetError):
                                pipe_open = False
            finally:
                if process.stdin and not process.stdin.is_closing():
                    process.stdin.close()
                    try:
                        await process.stdin.wait_closed()
                    except (BrokenPipeError, ConnectionResetError):
                        pass

        producer = asyncio.create_task(feed_telegram_stream())
        set_phase(user_id, "compressing")
        last_edit = 0.0
        while True:
            try:
                line = await asyncio.wait_for(process.stdout.readline(), timeout=0.5)
            except asyncio.TimeoutError:
                if is_cancelled(user_id):
                    await stop_process(process)
                    raise OperationCancelled()
                continue
            if not line:
                break
            if is_cancelled(user_id):
                raise OperationCancelled()
            if line.startswith(b"out_time_ms="):
                now = time.monotonic()
                if now - last_edit >= 3:
                    last_edit = now
                    try:
                        out_us = int(line.decode().strip().split("=", 1)[1] or 0)
                    except (ValueError, IndexError):
                        out_us = 0
                    progress = min(99.9, out_us / (duration * 10000)) if duration > 0 else 0.0
                    elapsed = time.monotonic() - started
                    out_size = output_path.stat().st_size if output_path.exists() else 0
                    if storage_headroom_bytes() < RESERVE_BYTES:
                        raise RuntimeError("Storage safety reserve reached during encoding.")
                    await safe_edit(status, _status(progress, elapsed, out_size, downloaded, total))

        # FFmpeg may reject MP4 streams that need random access. In that case,
        # retry from a temporary seekable file, but only when disk headroom is known.
        producer_error = None
        # Finish caching the stream if FFmpeg exits early on a non-faststart MP4.
        producer_result = await asyncio.gather(producer, return_exceptions=True)
        if producer_result and isinstance(producer_result[0], BaseException):
            producer_error = producer_result[0]
        return_code = await process.wait()

        if return_code != 0 or producer_error:
            if is_cancelled(user_id):
                raise OperationCancelled()
            if not total:
                raise RuntimeError(
                    "This MP4 needs a seekable input, but its size is unknown; "
                    "cannot safely reserve disk for the fallback."
                )
            free_disk = storage_headroom_bytes()
            required_free = RESERVE_BYTES + 50 * 1024 * 1024
            if free_disk < required_free:
                raise RuntimeError(
                    "This MP4 needs a seekable input, but there is not enough disk "
                    f"for a safe fallback. Need about {fmt_bytes(required_free)} free."
                )

            await safe_edit(
                status,
                "🔁 This MP4 needs a seekable input. Reusing the streamed temporary copy..."
            )
            output_path.unlink(missing_ok=True)
            if not input_path.exists() or input_path.stat().st_size == 0:
                raise RuntimeError("The streamed input cache is missing or empty.")
            fallback_args = list(args)
            fallback_args[fallback_args.index("pipe:0")] = str(input_path)
            set_phase(user_id, "compressing")
            process = await asyncio.create_subprocess_exec(
                *fallback_args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            fallback_started = time.monotonic()
            fallback_last_edit = 0.0
            while True:
                if is_cancelled(user_id):
                    await stop_process(process)
                    raise OperationCancelled()
                try:
                    line = await asyncio.wait_for(process.stdout.readline(), timeout=0.5)
                except asyncio.TimeoutError:
                    continue
                if not line:
                    break
                if line.startswith(b"out_time_ms="):
                    now = time.monotonic()
                    if now - fallback_last_edit >= 3:
                        fallback_last_edit = now
                        try:
                            out_us = int(line.decode(errors="ignore").strip().split("=", 1)[1] or 0)
                        except (ValueError, IndexError):
                            out_us = 0
                        progress = min(99.9, out_us / (duration * 10000)) if duration > 0 else 0.0
                        out_size = output_path.stat().st_size if output_path.exists() else 0
                        await safe_edit(
                            status,
                            _status(progress, now - fallback_started, out_size, downloaded, total)
                        )
            await process.wait()
            if process.returncode != 0:
                raise RuntimeError("FFmpeg could not process this MP4 even with a seekable input.")
            downloaded = input_path.stat().st_size
        input_path.unlink(missing_ok=True)
        if not output_path.exists() or output_path.stat().st_size == 0:
            raise RuntimeError("FFmpeg produced no output.")
        if storage_headroom_bytes() < RESERVE_BYTES:
            raise RuntimeError("Storage reserve reached; output was not uploaded.")

        output_size = output_path.stat().st_size
        set_phase(user_id, "uploading")
        await safe_edit(status, f"⬆️ Uploading result...\nStreamed: {fmt_bytes(downloaded)}\nOutput: {fmt_bytes(output_size)}")
        sent = await client.send_video(
            dest, str(output_path),
            caption=f"✅ **Streaming compression complete**\nInput streamed: `{fmt_bytes(downloaded)}`\nOutput: `{fmt_bytes(output_size)}`",
            supports_streaming=True, progress=progress_cb,
            progress_args=(status, time.time(), [0.0], "Upload", "Compressed video", user_id, client),
        )
        if is_cancelled(user_id):
            raise OperationCancelled()
        if sent is None:
            raise RuntimeError("Telegram did not complete the upload.")
        await safe_edit(status, "✅ Compressed video uploaded successfully.")

    except OperationCancelled:
        if producer and not producer.done():
            producer.cancel()
            await asyncio.gather(producer, return_exceptions=True)
        if process and process.returncode is None:
            await stop_process(process)
        await safe_edit(status, "🛑 Streaming compression cancelled.")
    except Exception as exc:
        await stop_process(process)
        if producer and not producer.done():
            producer.cancel()
            await asyncio.gather(producer, return_exceptions=True)
        if process and process.returncode is None:
            await stop_process(process)
        await safe_edit(status, f"❌ Streaming compression failed: `{str(exc)[:300]}`")
        raise
    finally:
        clear(user_id)
        shutil.rmtree(work_dir, ignore_errors=True)
