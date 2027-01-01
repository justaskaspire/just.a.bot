"""Streaming-input video compression (separate from the original .cp)."""
import asyncio
import shutil
import time
from pathlib import Path

import psutil
from pyrogram import filters
from pyrogram.types import Message

from bot import app
from config import Config
from utils.jobs import jobs_job
from utils.helpers import get_media_info, safe_filename
from utils.cancel_state import OperationCancelled, clear, is_cancelled, set_phase, start_phase
from utils.progress import fmt_bytes, fmt_eta, make_bar, progress_cb, safe_edit
from utils.message_cleanup import schedule_message_delete, send_and_schedule
from compression_profile import get_video_encoder_settings, build_video_filter

P = Config.CMD_PREFIX


async def _make_thumbnail(ffmpeg: str, video_path: Path, thumb_path: Path, duration: float = 0) -> bool:
    """Create a Telegram-compatible JPEG thumbnail. Failure is non-fatal."""
    timestamp = max(0.5, duration * 0.1) if duration > 0 else 1.0
    proc = await asyncio.create_subprocess_exec(
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-ss", str(timestamp), "-i", str(video_path),
        "-frames:v", "1", "-vf",
        "scale=320:320:force_original_aspect_ratio=decrease",
        "-q:v", "5", str(thumb_path),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        await asyncio.wait_for(proc.wait(), timeout=30)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return False
    return proc.returncode == 0 and thumb_path.exists() and 0 < thumb_path.stat().st_size <= 200 * 1024


def _format_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"

async def _probe_media(ffprobe: str, path: Path) -> dict:
    proc = await asyncio.create_subprocess_exec(ffprobe, '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
    except asyncio.TimeoutError:
        proc.kill(); await proc.wait(); return {}
    if proc.returncode != 0: return {}
    import json
    try: data = json.loads(stdout.decode(errors='replace'))
    except (ValueError, TypeError): return {}
    streams = data.get('streams', [])
    video = next((s for s in streams if s.get('codec_type') == 'video'), {})
    audio = next((s for s in streams if s.get('codec_type') == 'audio'), {})
    fmt = data.get('format', {})
    def number(v):
        try: return int(float(v))
        except (TypeError, ValueError): return 0
    def fps(v):
        try:
            n, d = v.split('/', 1); return round(float(n) / float(d), 2) if float(d) else 0
        except (AttributeError, ValueError, ZeroDivisionError): return 0
    return {'width': video.get('width'), 'height': video.get('height'), 'fps': fps(video.get('avg_frame_rate') or video.get('r_frame_rate')), 'video_codec': video.get('codec_name', 'unknown').upper(), 'video_bitrate': number(video.get('bit_rate') or fmt.get('bit_rate')), 'audio_codec': audio.get('codec_name', 'none').upper(), 'audio_bitrate': number(audio.get('bit_rate')), 'duration': number(fmt.get('duration'))}

def _rate_text(value):
    return str(round(value / 1000)) + ' kbps' if value else 'unknown'

def _media_line(info):
    dims = str(info.get('width')) + '×' + str(info.get('height')) if info.get('width') and info.get('height') else 'unknown resolution'
    rate = (str(info['fps']) + ' FPS') if info.get('fps') else 'FPS unknown'
    return dims + ' · ' + rate + ' · ' + str(info.get('video_codec') or 'unknown') + '\nBitrate: ' + _rate_text(info.get('video_bitrate', 0))

def _savings_text(original_size, output_size):
    saved = max(0, original_size - output_size)
    percent = saved / original_size * 100 if original_size else 0
    return '📉 Saved: ' + fmt_bytes(saved) + ' (' + format(percent, '.1f') + '%)'
TEMP = Path("temp")
TEMP.mkdir(exist_ok=True)
RESERVE_BYTES = 150 * 1024 * 1024


def _status(progress, elapsed, output_size, downloaded, total, encoder, crf):
    eta = elapsed * (100 - progress) / progress if progress > 0 else 0
    return (
        f"⚙️ Compressing · {progress:.1f}%\n"
        f"📦 {fmt_bytes(output_size)} · ⏱️ {fmt_eta(elapsed)} · ETA {fmt_eta(eta)}\n"
        f"Send {P}cancel to stop."
    )



@app.on_message(filters.me & filters.command("sc", prefixes=P))
@jobs_job("Streaming compression")
async def cmd_streamcompress(client, msg: Message):
    source = msg.reply_to_message
    dest = msg.chat.id
    await msg.delete()

    if not source:
        note = await send_and_schedule(client,dest, f"Reply to a video with `{P}sc`.")
        await asyncio.sleep(7)
        await note.delete()
        return

    media = get_media_info(source)
    if not media or media.get("type") not in ("video", "video_note", "animation", "document"):
        await send_and_schedule(client,dest, "❌ Please reply to a video message.")
        return
    if media.get("type") == "document" and not (media.get("mime") or "").startswith("video/"):
        await send_and_schedule(client,dest, "❌ The replied document is not recognized as a video.")
        return

    total = int(media.get("size") or 0)
    if total and total > Config.MAX_DL_BYTES:
        await send_and_schedule(client,dest, f"❌ Video exceeds the configured limit ({fmt_bytes(Config.MAX_DL_BYTES)}).")
        return

    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        await send_and_schedule(client,dest, "❌ FFmpeg and FFprobe are required on this host.")
        return

    # Input is streamed from Telegram; only the encoded output needs local disk.
    free_disk = psutil.disk_usage(str(TEMP)).free
    if free_disk < RESERVE_BYTES + 50 * 1024 * 1024:
        await send_and_schedule(client,
            dest,
            "❌ Not enough free disk space for a safe output file. "
            f"Keep at least {fmt_bytes(RESERVE_BYTES + 50 * 1024 * 1024)} free."
        )
        return

    try:
        encoder, video_options = get_video_encoder_settings(ffmpeg)
    except RuntimeError as exc:
        await send_and_schedule(client,dest, f"❌ {exc}")
        return

    crf = 27 if encoder == "libx265" else 26
    user_id = client.me.id
    work_dir = TEMP / f"streamcompress_{msg.id}"
    work_dir.mkdir(parents=True, exist_ok=True)
    output_path = work_dir / "stream-compressed.mp4"
    output_file_name = safe_filename(Path(media.get("name") or "video").stem) + ".mp4"
    status = await client.send_message(dest, "🌊 Connecting to Telegram media stream...")
    process = None
    producer = None
    downloaded = 0
    started = time.monotonic()
    duration = float(getattr(source.video, "duration", 0) if source.video else getattr(source.video_note, "duration", 0) if source.video_note else getattr(source.animation, "duration", 0) if source.animation else 0)
    media_obj = source.video or source.video_note or source.animation or source.document
    original_info = {"width": getattr(media_obj, "width", None), "height": getattr(media_obj, "height", None), "fps": 0, "video_codec": "unknown", "video_bitrate": int(total * 8 / duration) if total and duration else 0, "audio_codec": "unknown", "audio_bitrate": 0, "duration": duration}

    try:
        start_phase(user_id, "downloading")
        args = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-i", "pipe:0",
            "-map", "0:v:0", "-vf", build_video_filter(),
            *video_options,
            "-map", "0:a:0?", "-c:a", "aac", "-b:a", "48k",
            "-f", "mp4", "-movflags", "+faststart",
            "-progress", "pipe:1", "-nostats", str(output_path),
        ]
        process = await asyncio.create_subprocess_exec(
            *args, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )

        async def feed_telegram_stream():
            nonlocal downloaded
            try:
                async for chunk in client.stream_media(source):
                    if is_cancelled(user_id):
                        raise OperationCancelled()
                    process.stdin.write(chunk)
                    await process.stdin.drain()
                    downloaded += len(chunk)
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
                    process.terminate()
                    await process.wait()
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
                    if psutil.disk_usage(str(TEMP)).free < RESERVE_BYTES:
                        raise RuntimeError("Storage safety reserve reached during encoding.")
                    await safe_edit(status, _status(progress, elapsed, out_size, downloaded, total, encoder, crf))

        # FFmpeg may reject MP4 streams that need random access. In that case,
        # retry from a temporary seekable file, but only when disk headroom is known.
        producer_error = None
        if not producer.done():
            producer.cancel()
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
            free_disk = psutil.disk_usage(str(TEMP)).free
            required_free = total + RESERVE_BYTES + 50 * 1024 * 1024
            if free_disk < required_free:
                raise RuntimeError(
                    "This MP4 needs a seekable input, but there is not enough disk "
                    f"for a safe fallback. Need about {fmt_bytes(required_free)} free."
                )

            await safe_edit(
                status,
                "🔁 This MP4 needs a seekable input. Downloading a temporary copy "
                "and retrying with FFmpeg..."
            )
            input_path = work_dir / "seekable-input.mp4"
            output_path.unlink(missing_ok=True)
            set_phase(user_id, "downloading")
            downloaded_path = await client.download_media(
                source, file_name=str(input_path), progress=progress_cb,
                progress_args=(status, time.time(), [0.0], "Download", "Seekable fallback", user_id, client),
            )
            if is_cancelled(user_id):
                raise OperationCancelled()
            if not downloaded_path or not input_path.exists() or input_path.stat().st_size == 0:
                raise RuntimeError("Could not download a temporary seekable input.")

            fallback_args = list(args)
            fallback_args[fallback_args.index("pipe:0")] = str(input_path)
            set_phase(user_id, "compressing")
            process = await asyncio.create_subprocess_exec(
                *fallback_args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            # Drain stderr concurrently so FFmpeg cannot block on a full pipe.
            stderr_task = asyncio.create_task(process.stderr.read())
            fallback_started = time.monotonic()
            last_output = fallback_started
            last_edit = 0.0
            fallback_stalled = False
            while True:
                if is_cancelled(user_id):
                    process.terminate()
                    await process.wait()
                    await asyncio.gather(stderr_task, return_exceptions=True)
                    raise OperationCancelled()
                try:
                    line = await asyncio.wait_for(process.stdout.readline(), timeout=0.5)
                except asyncio.TimeoutError:
                    if time.monotonic() - last_output > 180:
                        fallback_stalled = True
                        process.kill()
                        await process.wait()
                        break
                    continue
                if not line:
                    break

                last_output = time.monotonic()
                if line.startswith(b"out_time_ms="):
                    try:
                        out_us = int(line.decode().strip().split("=", 1)[1] or 0)
                    except (ValueError, IndexError):
                        out_us = 0
                    progress = min(99.9, out_us / (duration * 10000)) if duration > 0 else 0.0
                    now = time.monotonic()
                    if now - last_edit >= 3:
                        last_edit = now
                        elapsed = now - started
                        out_size = output_path.stat().st_size if output_path.exists() else 0
                        await safe_edit(
                            status,
                            _status(progress, elapsed, out_size, downloaded, total, encoder, crf),
                        )

            await process.wait()
            fallback_stderr = await stderr_task
            if fallback_stalled:
                raise RuntimeError(
                    "FFmpeg fallback encoding stalled for 3 minutes without progress."
                )
            if process.returncode != 0:
                detail = fallback_stderr.decode(errors="replace").strip()
                raise RuntimeError(
                    "FFmpeg could not process this MP4 even with a seekable input"
                    + (f": {detail[-220:]}" if detail else ".")
                )
            downloaded = input_path.stat().st_size
        if not output_path.exists() or output_path.stat().st_size == 0:
            raise RuntimeError("FFmpeg produced no output.")
        if psutil.disk_usage(str(TEMP)).free < RESERVE_BYTES:
            raise RuntimeError("Storage reserve reached; output was not uploaded.")

        output_size = output_path.stat().st_size
        if downloaded and output_size >= downloaded:
            await safe_edit(
                status,
                "ℹ️ **This video is already efficiently compressed.**\n"
                f"Original: {fmt_bytes(downloaded)}\n"
                f"New encode: {fmt_bytes(output_size)}\n"
                "The new file is not smaller, so I kept the original instead."
            )
            return
        set_phase(user_id, "uploading")
        await safe_edit(status, f"⬆️ Uploading result...\nStreamed: {fmt_bytes(downloaded)}\nOutput: {fmt_bytes(output_size)}")
        output_info = await _probe_media(ffprobe, output_path)
        processing_time = time.monotonic() - started
        thumb_path = work_dir / "thumbnail.jpg"
        has_thumb = await _make_thumbnail(ffmpeg, output_path, thumb_path, duration)
        sent = await client.send_video(
            dest, str(output_path),
            file_name=output_file_name,
            thumb=str(thumb_path) if has_thumb else None,
            duration=int(round(output_info.get("duration") or duration)),
            width=int(output_info.get("width") or 0) or None,
            height=int(output_info.get("height") or 0) or None,
            caption=(f"✓ **just.a.bot · COMPRESSION COMPLETE**\n\n"
                     f"📦 Size: {fmt_bytes(downloaded)} → {fmt_bytes(output_size)}\n"
                     f"{_savings_text(downloaded, output_size)}\n\n"
                     f"**ORIGINAL FILE**\n{_media_line(original_info)}\n"
                     f"Audio: {original_info.get('audio_codec', 'unknown')} {_rate_text(original_info.get('audio_bitrate', 0))}\n\n"
                     f"**COMPRESSED FILE**\n{_media_line(output_info)}\n"
                     f"Audio: {output_info.get('audio_codec', 'unknown')} {_rate_text(output_info.get('audio_bitrate', 0))}\n"
                     f"CRF {crf} · medium\n\n"
                     f"⏱ Duration: {_format_duration(duration)}\n"
                     f"🕒 Processing time: {_format_duration(processing_time)}"),
            supports_streaming=True, progress=progress_cb,
            progress_args=(status, time.time(), [0.0], "Upload", "Compressed video", user_id, client),
        )
        if is_cancelled(user_id):
            raise OperationCancelled()
        if sent is None:
            raise RuntimeError("Telegram did not complete the upload.")
        await status.delete()

    except OperationCancelled:
        if producer and not producer.done():
            producer.cancel()
            await asyncio.gather(producer, return_exceptions=True)
        if process and process.returncode is None:
            process.terminate()
            await process.wait()
        await safe_edit(status, "⏹ **Operation cancelled**\nStreaming compression stopped.")
        await asyncio.sleep(3)
        await status.delete()
    except Exception as exc:
        if producer and not producer.done():
            producer.cancel()
            await asyncio.gather(producer, return_exceptions=True)
        if process and process.returncode is None:
            process.terminate()
            await process.wait()
        await safe_edit(status, f"✕ **Compression failed**\n `{str(exc)[:300]}`")
    finally:
        schedule_message_delete(status, delay=3 * 60 * 60)
        clear(user_id)
        shutil.rmtree(work_dir, ignore_errors=True)
