"""Single-pass CRF video compression with live progress estimates."""
import asyncio
import logging
import os
import shutil
import time
from pathlib import Path

import psutil
from pyrogram import filters
from pyrogram.types import InputMediaVideo, Message

from bot import app
from utils.jobs import jobs_job
from config import Config
from utils.cancel_state import (
    OperationCancelled, clear, is_cancelled, set_phase, start_phase,
)
from utils.helpers import get_media_info, safe_filename
from utils.progress import fmt_bytes, fmt_eta, progress_cb, make_bar, safe_edit
from utils.message_cleanup import edit_and_schedule, schedule_message_delete
from compression_profile import get_video_encoder_settings, build_video_filter

P = Config.CMD_PREFIX
log = logging.getLogger(__name__)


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


async def _probe_duration(ffprobe: str, path: Path) -> float:
    proc = await asyncio.create_subprocess_exec(
        ffprobe, "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError("FFprobe timed out while reading the video duration.")
    if proc.returncode != 0:
        detail = stderr.decode(errors="replace").strip()
        raise RuntimeError(
            "FFprobe could not read the video duration."
            + (f" {detail[-250:]}" if detail else "")
        )
    try:
        duration = float(stdout.decode(errors="replace").strip())
    except (TypeError, ValueError):
        raise RuntimeError("FFprobe returned an invalid video duration.")
    if duration <= 0:
        raise RuntimeError("The video has no valid duration.")
    return duration


def _compression_status(progress, elapsed, output_size, encoder="libx265", crf=27, source_info=None):
    eta = elapsed * (100 - progress) / progress if progress > 0 else 0
    return (
        f"⚙️ Compressing · {progress:.1f}%\n"
        f"📦 {fmt_bytes(output_size)} · ⏱️ {fmt_eta(elapsed)} · ETA {fmt_eta(eta)}\n"
        f"Send {P}cancel to stop."
    )


async def _compress_single(client, msg: Message, batch_results=None, batch_dir=None, batch_report=None, batch_index=0, batch_total=0):
    source = msg.reply_to_message
    dest = msg.chat.id

    if not source:
        note = await client.send_message(dest, f"Reply to a video with `{P}cp`.")
        await asyncio.sleep(7)
        await note.delete()
        return

    media = get_media_info(source)
    if not media or media.get("type") not in ("video", "video_note", "animation", "document"):
        note = await client.send_message(dest, "Please reply to a video file.")
        await asyncio.sleep(7)
        await note.delete()
        return
    if media.get("type") == "document" and not (media.get("mime") or "").startswith("video/"):
        note = await client.send_message(dest, "The replied file is not a recognized video.")
        await asyncio.sleep(7)
        await note.delete()
        return

    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        await client.send_message(dest, "❌ FFmpeg and FFprobe are required but were not found.")
        return

    size = int(media.get("size") or 0)
    if size and size > Config.MAX_DL_BYTES:
        await client.send_message(dest, f"❌ Video exceeds the configured download limit ({fmt_bytes(Config.MAX_DL_BYTES)}).")
        return
    free_disk = psutil.disk_usage(str(TEMP)).free
    required = max(100 * 1024 * 1024, int(size * 1.5))
    if size and free_disk < required:
        await client.send_message(
            dest,
            "❌ Not enough free disk space to safely process this video.\n"
            f"📹 Video size: {size / (1024 ** 2):.2f} MB",
        )
        return

    try:
        encoder, video_options = get_video_encoder_settings(ffmpeg)
    except RuntimeError as exc:
        await client.send_message(dest, f"❌ {exc}")
        return

    user_id = client.me.id
    work_dir = TEMP / f"compress_{msg.id}"
    work_dir.mkdir(parents=True, exist_ok=True)
    input_suffix = Path(media.get("name") or "").suffix or ".bin"
    input_path = work_dir / f"original{input_suffix}"
    output_path = work_dir / "compressed.mp4"
    output_file_name = safe_filename(Path(media.get("name") or "video").stem) + ".mp4"
    job_started = time.monotonic()
    status = await client.send_message(dest, "⬇️ Downloading video...")
    start_phase(user_id, "downloading")
    process = None

    async def update_batch_stage(stage):
        if batch_report is not None:
            await safe_edit(
                batch_report,
                f"📦 **Batch compression**\n\nProcessing: {batch_index}/{batch_total}\nStage: {stage}\nCompleted before this video: {batch_index - 1}"
            )

    try:
        await update_batch_stage("Downloading")
        downloaded = await asyncio.wait_for(client.download_media(
            source, file_name=str(input_path), progress=progress_cb,
            progress_args=(status, time.time(), [0.0], "Download", "Original video", user_id, client),
        ), timeout=20 * 60)
        if not downloaded:
            raise RuntimeError("Telegram did not return a downloaded file.")
        if is_cancelled(user_id):
            raise OperationCancelled()

        actual_input = Path(downloaded)
        actual_size = actual_input.stat().st_size
        await update_batch_stage("Probing video")
        if actual_size == 0:
            raise RuntimeError("Downloaded video is empty.")
        original_info = await _probe_media(ffprobe, actual_input)
        duration = await _probe_duration(ffprobe, actual_input)
        original_info["duration"] = duration

        await update_batch_stage("Compressing")
        set_phase(user_id, "compressing")
        encode_started = time.monotonic()
        crf = 27 if encoder == "libx265" else 26
        await safe_edit(status, _compression_status(0, 0, 0, encoder, crf, original_info))

        args = [
            ffmpeg, "-y", "-i", str(actual_input),
            "-map", "0:v:0", "-vf", build_video_filter(),
            *video_options,
            "-map", "0:a:0?", "-c:a", "aac", "-b:a", "48k",
            "-f", "mp4", "-movflags", "+faststart",
            "-progress", "pipe:1", "-nostats", str(output_path),
        ]

        stderr_path = work_dir / "ffmpeg-error.log"
        with stderr_path.open("wb") as stderr_file:
            process = await asyncio.create_subprocess_exec(
                *args, stdout=asyncio.subprocess.PIPE, stderr=stderr_file,
            )
            last_edit = 0.0
            last_activity = time.monotonic()
            while True:
                try:
                    line = await asyncio.wait_for(process.stdout.readline(), timeout=0.5)
                except asyncio.TimeoutError:
                    if is_cancelled(user_id):
                        process.terminate()
                        await process.wait()
                        raise OperationCancelled()
                    if time.monotonic() - last_activity >= 180:
                        process.kill()
                        await process.wait()
                        detail = stderr_path.read_text(errors="replace")[-500:].strip()
                        raise RuntimeError(
                            "FFmpeg made no progress for 180 seconds."
                            + (f" FFmpeg: {detail}" if detail else "")
                        )
                    continue
                if not line:
                    break
                last_activity = time.monotonic()
                if is_cancelled(user_id):
                    process.terminate()
                    await process.wait()
                    raise OperationCancelled()
                if line.startswith(b"out_time_ms="):
                    now = time.monotonic()
                    if now - last_edit >= 3:
                        last_edit = now
                        try:
                            elapsed_us = int(line.decode(errors="ignore").strip().split("=", 1)[1] or 0)
                        except (ValueError, IndexError):
                            elapsed_us = 0
                        progress = min(99.9, max(0.0, elapsed_us / max(duration * 1_000_000, 1) * 100))
                        output_size = output_path.stat().st_size if output_path.exists() else 0
                        elapsed = time.monotonic() - encode_started
                        await safe_edit(status, _compression_status(progress, elapsed, output_size, encoder, crf, original_info))

        return_code = await process.wait()
        if return_code != 0:
            raise RuntimeError("FFmpeg single-pass encoding failed.")

        await update_batch_stage("Checking compressed video")
        if not output_path.exists() or output_path.stat().st_size == 0:
            raise RuntimeError("FFmpeg did not create a valid compressed video.")

        compressed_size = output_path.stat().st_size
        if compressed_size >= actual_size:
            await safe_edit(
                status,
                "ℹ️ **This video is already efficiently compressed.**\n"
                f"Original: {fmt_bytes(actual_size)}\n"
                f"New encode: {fmt_bytes(compressed_size)}\n"
                "The new file is not smaller, so I kept the original instead."
            )
            return "unchanged"
        await safe_edit(status, f"⚙️ **Compression complete**\n{make_bar(100)} **100.0%**")
        set_phase(user_id, "uploading")
        await safe_edit(
            status,
            "📦 Adding compressed video to the batch..." if batch_results is not None else
            "⬆️ Uploading compressed video...\n"
            f"Original: {fmt_bytes(actual_size)}\nCompressed: {fmt_bytes(compressed_size)}"
        )
        if batch_results is not None:
            await update_batch_stage("Reading compressed video details")
        output_info = await _probe_media(ffprobe, output_path)
        processing_time = time.monotonic() - job_started
        thumb_path = work_dir / "thumbnail.jpg"
        if batch_results is not None:
            await update_batch_stage("Creating thumbnail")
        has_thumb = await _make_thumbnail(ffmpeg, output_path, thumb_path, duration)
        if batch_results is not None:
            await update_batch_stage("Copying compressed file into batch")
            item_dir = Path(batch_dir) / f"{len(batch_results) + 1:03d}"
            item_dir.mkdir(parents=True, exist_ok=True)
            batch_output = item_dir / output_file_name
            await asyncio.wait_for(asyncio.to_thread(shutil.copy2, output_path, batch_output), timeout=120)
            batch_thumb = item_dir / "thumbnail.jpg"
            if has_thumb:
                await asyncio.wait_for(asyncio.to_thread(shutil.copy2, thumb_path, batch_thumb), timeout=30)
            await update_batch_stage("Saving batch result")
            batch_results.append({
                "path": batch_output,
                "thumb": batch_thumb if has_thumb else None,
                "name": output_file_name,
                "original_size": actual_size,
                "output_size": compressed_size,
                "original_info": original_info,
                "output_info": output_info,
                "crf": crf,
                "duration": duration,
                "processing_time": processing_time,
                "caption": (f"📦 {output_file_name}\n"
                            f"Size: {fmt_bytes(actual_size)} → {fmt_bytes(compressed_size)}\n"
                            f"{_savings_text(actual_size, compressed_size)}\n"
                            f"Original: {_media_line(original_info)} · Audio: {original_info.get('audio_codec', 'unknown')} {_rate_text(original_info.get('audio_bitrate', 0))}\n"
                            f"Compressed: {_media_line(output_info)} · Audio: {output_info.get('audio_codec', 'unknown')} {_rate_text(output_info.get('audio_bitrate', 0))}\n"
                            f"Duration: {_format_duration(duration)} · Processing: {_format_duration(processing_time)} · CRF {crf}"),
            })
            await update_batch_stage("Batch result saved")
            try:
                await asyncio.wait_for(
                    safe_edit(status, "✅ Added to the batch. Preparing the next video..."),
                    timeout=10,
                )
            except asyncio.TimeoutError:
                pass
            sent = True
        else:
            sent = await client.send_video(
                dest, str(output_path),
            file_name=output_file_name,
            thumb=str(thumb_path) if has_thumb else None,
            duration=int(round(output_info.get("duration") or duration)),
            width=int(output_info.get("width") or 0) or None,
            height=int(output_info.get("height") or 0) or None,
            caption=(f"✓ **just.a.bot · COMPRESSION COMPLETE**\n\n"
                     f"📦 Size: {fmt_bytes(actual_size)} → {fmt_bytes(compressed_size)}\n"
                     f"{_savings_text(actual_size, compressed_size)}\n\n"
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
        return "success"

    except OperationCancelled:
        if process and process.returncode is None:
            process.terminate()
            await process.wait()
        await safe_edit(status, "⏹ **Operation cancelled**\nCompression stopped.")
        await asyncio.sleep(3)
        await status.delete()
        return "cancelled"
    except Exception as e:
        try:
            await safe_edit(status, f"✕ **Compression failed**\n `{str(e)[:250]}`")
        except Exception:
            pass
        return "failed"
    finally:
        schedule_message_delete(status, delay=3 * 60 * 60)
        clear(user_id)
        shutil.rmtree(work_dir, ignore_errors=True)


class _BatchMessage:
    """Small message adapter so the existing single-video pipeline stays unchanged."""
    def __init__(self, command, source):
        self.chat = command.chat
        self.id = source.id
        self.reply_to_message = source

    async def delete(self):
        return None


def _is_compressible_video(message):
    media = get_media_info(message)
    if not media or media.get("type") not in ("video", "video_note", "animation", "document"):
        return False
    if media.get("type") == "document" and not (media.get("mime") or "").startswith("video/"):
        return False
    caption = (getattr(message, "caption", None) or "").lower()
    return "compressed by just.a.bot" not in caption


async def _find_recent_videos(client, chat_id, before_message_id, count):
    """Select the newest N eligible videos before the command, then restore upload order."""
    selected = []
    async for item in client.get_chat_history(chat_id, limit=1000):
        if item.id >= before_message_id:
            continue
        if _is_compressible_video(item):
            selected.append(item)
            if len(selected) >= count:
                break
    selected.reverse()
    return selected


async def _send_batch_group(client, chat_id, chunk):
    """Send one batch chunk: an album for 2-10 videos, send_video() for one.

    Paths are passed as strings, so Kurigram opens and closes the files itself.
    """
    options = [
        {
            "thumb": str(item["thumb"]) if item["thumb"] else None,
            "caption": item["caption"],
            "duration": int(round(item.get("output_info", {}).get("duration") or item["duration"])),
            "width": int(item.get("output_info", {}).get("width") or 0),
            "height": int(item.get("output_info", {}).get("height") or 0),
            "supports_streaming": True,
        }
        for item in chunk
    ]
    if len(chunk) == 1:
        sent = await client.send_video(
            chat_id, str(chunk[0]["path"]), file_name=chunk[0]["name"], **options[0]
        )
        return [sent] if sent else []
    return await client.send_media_group(chat_id, [
        # no_sound matches the send_video() default, so silent videos stay videos.
        InputMediaVideo(media=str(item["path"]), no_sound=True, **extra)
        for item, extra in zip(chunk, options)
    ])


@app.on_message(filters.me & filters.command("cp", prefixes=P))
@jobs_job("Compress")
async def cmd_compress(client, msg: Message):
    parts = (msg.text or "").split()
    count = None
    if len(parts) > 1:
        if len(parts) != 2 or not parts[1].isdigit():
            await edit_and_schedule(msg,f"Usage: {P}cp <number>, or reply to one video with {P}cp.")
            return
        count = int(parts[1])
        if not 1 <= count <= 100:
            await edit_and_schedule(msg,"Choose a batch size from 1 to 100.")
            return

    if count is None:
        await msg.delete()
        await _compress_single(client, msg)
        return

    await msg.delete()
    videos = await _find_recent_videos(client, msg.chat.id, msg.id, count)
    if not videos:
        await client.send_message(msg.chat.id, "❌ No eligible videos found before this command.")
        return

    batch_dir = TEMP / f"batch_{msg.id}"
    batch_dir.mkdir(parents=True, exist_ok=True)
    batch_results = []
    succeeded = unchanged = failed = 0
    delivered = 0
    stopped = False
    report = await client.send_message(
        msg.chat.id,
        f"📦 **Batch compression started**\nSelected: {len(videos)}/{count}\nPreparing grouped delivery..."
    )
    try:
        for index, source in enumerate(videos, 1):
            await safe_edit(
                report,
                f"📦 **Batch compression**\n\nProcessing: {index}/{len(videos)}\nCompressed: {succeeded}\nUnchanged: {unchanged}\nFailed: {failed}"
            )
            result = await _compress_single(
                client, _BatchMessage(msg, source), batch_results, batch_dir,
                batch_report=report, batch_index=index, batch_total=len(videos),
            )
            if result == "cancelled":
                stopped = True
                break
            if result == "success":
                succeeded += 1
            elif result == "unchanged":
                unchanged += 1
            else:
                failed += 1

        upload_failed = 0
        upload_errors = []
        upload_groups = (len(batch_results) + 9) // 10
        for group_index, start in enumerate(range(0, len(batch_results), 10), 1):
            chunk = batch_results[start:start + 10]
            first_item = start + 1
            last_item = start + len(chunk)
            await safe_edit(
                report,
                f"📤 **Uploading batch album**\n\n"
                f"Group: {group_index}/{upload_groups}\n"
                f"Videos: {first_item}-{last_item}/{len(batch_results)}\n"
                f"Delivered: {delivered}/{len(batch_results)}\n"
                f"Upload failures: {upload_failed}"
            )
            try:
                sent_group = await asyncio.wait_for(
                    _send_batch_group(client, msg.chat.id, chunk),
                    timeout=20 * 60,
                )
                if not sent_group or len(sent_group) != len(chunk):
                    raise RuntimeError(
                        f"Telegram returned {len(sent_group or [])} messages for {len(chunk)} videos."
                    )
                delivered += len(sent_group)
                for item in chunk:
                    shutil.rmtree(Path(item["path"]).parent, ignore_errors=True)
            except Exception as exc:
                log.exception("Batch upload failed for group %s/%s", group_index, upload_groups)
                upload_failed += len(chunk)
                upload_errors.append(f"Group {group_index}: {type(exc).__name__}: {str(exc)[:180]}")
                await safe_edit(
                    report,
                    f"⚠️ **Batch album upload issue**\n\n"
                    f"Group: {group_index}/{upload_groups}\n"
                    f"Videos: {first_item}-{last_item}/{len(batch_results)}\n"
                    f"Delivered: {delivered}/{len(batch_results)}\n"
                    f"Upload failures: {upload_failed}\n"
                    f"Error: {type(exc).__name__}: {str(exc)[:250]}\n"
                    f"Continuing with the next group..."
                )
            else:
                await safe_edit(
                    report,
                    f"📤 **Batch album progress**\n\n"
                    f"Groups sent: {group_index}/{upload_groups}\n"
                    f"Delivered: {delivered}/{len(batch_results)}\n"
                    f"Upload failures: {upload_failed}"
                )

        total_original = sum(item["original_size"] for item in batch_results)
        total_output = sum(item["output_size"] for item in batch_results)
        total_saved = max(0, total_original - total_output)
        percent = total_saved / total_original * 100 if total_original else 0
        total_time = sum(item["processing_time"] for item in batch_results)
        title = "🛑 **Batch stopped**" if stopped else "✅ **Batch finished**"
        lines = [
            title, "",
            f"📦 Delivered: {delivered}/{len(batch_results)} videos",
            f"⚠️ Upload failed: {upload_failed}",
            f"⏭️ Unchanged: {unchanged}",
            f"❌ Compression failed: {failed}",
            f"💾 Total size: {fmt_bytes(total_original)} → {fmt_bytes(total_output)}",
            f"📉 Total saved: {fmt_bytes(total_saved)} ({percent:.1f}%)",
            f"⏱️ Total processing time: {_format_duration(total_time)}",
        ]
        if upload_errors:
            lines.extend(["", "📋 **Upload errors**"])
            lines.extend(upload_errors[:5])
            lines.append(f"🗂 Undelivered files kept in: {batch_dir} (cleared on bot restart)")
        lines.extend(["", "📋 **Full video details**"])
        for index, item in enumerate(batch_results, 1):
            lines.extend([f"{index}. {item['caption']}", ""])
        await safe_edit(report, "\n".join(lines)[:4000])
    finally:
        schedule_message_delete(report, delay=3 * 60 * 60)
        # Keep compressed files that were never delivered.
        if delivered == len(batch_results):
            shutil.rmtree(batch_dir, ignore_errors=True)
