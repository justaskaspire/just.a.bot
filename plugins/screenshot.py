"""Extract one or more still frames from a replied-to video using system FFmpeg."""
import asyncio
import json
import math
import re
import shutil
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

import psutil
from pyrogram import filters
from pyrogram.types import Message

from bot import app
from utils.jobs import jobs_job
from utils.message_cleanup import edit_and_schedule, schedule_message_delete
from config import Config
from utils.cancel_state import (
    OperationCancelled, clear, get_phase, is_cancelled, set_phase, start_phase,
)
from utils.helpers import get_media_info
from utils.progress import fmt_bytes, progress_cb, make_bar

P = Config.CMD_PREFIX
TEMP = Path("temp")
TEMP.mkdir(exist_ok=True)

VIDEO_EXTENSIONS = {
    ".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi",
    ".mpeg", ".mpg", ".ts", ".3gp",
}
TIME_RE = re.compile(r"^(?:(\d+):)?([0-5]?\d):([0-5]?\d(?:\.\d+)?)$")


def _parse_timestamp(value: str):
    """Parse HH:MM:SS, MM:SS, or MM:SS.sss into seconds."""
    match = TIME_RE.fullmatch(value)
    if not match:
        return None
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2))
    seconds = float(match.group(3))
    if seconds >= 60:
        return None
    return hours * 3600 + minutes * 60 + seconds


async def _probe_video_info(ffprobe: str, path: Path) -> dict:
    proc = await asyncio.create_subprocess_exec(
        ffprobe, "-v", "error",
        "-show_entries", "format=duration,format_name:stream=codec_type,width,height",
        "-of", "json", str(path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError("FFprobe timed out while reading the video.")

    if proc.returncode != 0:
        raise RuntimeError("Could not read video metadata. The file may be damaged or unsupported.")

    try:
        data = json.loads(stdout.decode())
        duration = float(data.get("format", {}).get("duration") or 0)
    except (TypeError, ValueError, json.JSONDecodeError):
        raise RuntimeError("The video metadata could not be read.")

    if not math.isfinite(duration) or duration <= 0:
        raise RuntimeError("The video has no valid duration.")

    video_stream = next(
        (stream for stream in data.get("streams", []) if stream.get("codec_type") == "video"),
        {},
    )
    return {
        "duration": duration,
        "width": video_stream.get("width"),
        "height": video_stream.get("height"),
        "format": data.get("format", {}).get("format_name"),
    }


def _format_duration(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _format_elapsed(seconds: float) -> str:
    total = max(0, int(seconds))
    minutes, secs = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes}m {secs}s"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def _format_video_summary(
    name: str, size: int, info: dict, images: list[Path], elapsed: float
) -> str:
    duration = _format_duration(info["duration"])
    resolution = (
        f'{info["width"]}×{info["height"]}'
        if info.get("width") and info.get("height") else "Unknown"
    )
    container = (info.get("format") or "Unknown").split(",")[0].upper()
    image_sizes = [path.stat().st_size for path in images]
    total_image_size = sum(image_sizes)
    average_image_size = total_image_size / len(image_sizes) if image_sizes else 0
    return (
        "📋 Screenshot source info\n"
        f"🎞 File: {name}\n"
        f"📦 Original video size: {fmt_bytes(size)}\n"
        f"⏱ Duration: {duration}\n"
        f"📐 Original video resolution: {resolution}\n"
        f"🗂 Video format: {container}\n"
        "\n📸 Screenshot output\n"
        "🖼 Extracted frames: temporary full-resolution PNG (lossless)\n"
        f"📐 Screenshot resolution: {resolution}\n"

        f"📦 Temporary extracted PNG size: {fmt_bytes(total_image_size)}\n"
        f"📄 Average size per screenshot: {fmt_bytes(int(average_image_size))}\n"
        f"🔢 Screenshots generated: {len(images)}\n"
        f"⏱ Total processing time: {_format_elapsed(elapsed)}"
    )




MAX_SMALL_CONTACT_SHEET_BYTES = 150 * 1024
MAX_MEDIUM_CONTACT_SHEET_BYTES = 200 * 1024
MAX_LARGE_CONTACT_SHEET_BYTES = 500 * 1024


def _contact_sheet_limit(frame_count: int, automatic: bool = False) -> int:
    """Return the output cap for this screenshot request."""
    if automatic:
        return MAX_MEDIUM_CONTACT_SHEET_BYTES
    if frame_count <= 10:
        return MAX_SMALL_CONTACT_SHEET_BYTES
    if frame_count <= 30:
        return MAX_MEDIUM_CONTACT_SHEET_BYTES
    return MAX_LARGE_CONTACT_SHEET_BYTES


def _build_contact_sheet(images: list[Path], timestamps: list[float]) -> Image.Image:
    """Build one PNG overview sheet with numbered, timestamped frames."""
    count = len(images)
    columns = min(15, max(1, math.ceil(math.sqrt(count))))
    rows = math.ceil(count / columns)
    tile_width, image_height, label_height = 320, 180, 32
    tile_height = image_height + label_height
    sheet = Image.new("RGB", (columns * tile_width, rows * tile_height), (24, 27, 32))
    draw = ImageDraw.Draw(sheet)

    for index, (path, timestamp) in enumerate(zip(images, timestamps)):
        with Image.open(path) as source:
            frame = ImageOps.contain(source.convert("RGB"), (tile_width, image_height))
        x = (index % columns) * tile_width
        y = (index // columns) * tile_height
        sheet.paste(frame, (x + (tile_width - frame.width) // 2,
                            y + (image_height - frame.height) // 2))
        frame.close()
        total_seconds = max(0, int(timestamp))
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        label = f"{index + 1:03d}  {hours:02d}:{minutes:02d}:{seconds:02d}"
        draw.rectangle((x, y + image_height, x + tile_width, y + tile_height),
                       fill=(38, 42, 49))
        draw.text((x + 8, y + image_height + 7), label, fill=(245, 247, 250))
    return sheet


def _create_png_contact_sheet(
    images: list[Path], timestamps: list[float], output: Path,
    max_bytes: int,
) -> dict:
    """Create a lossless PNG contact sheet within the request's byte limit.

    If the full-size sheet exceeds the limit, reduce its pixel dimensions.
    The PNG encoding remains lossless at the resulting dimensions.
    """
    sheet = _build_contact_sheet(images, timestamps)
    columns = min(15, max(1, math.ceil(math.sqrt(len(images)))))
    rows = math.ceil(len(images) / columns)
    best = None
    try:
        low, high = 0.02, 1.0
        for _ in range(18):
            scale = high if best is None else (low + high) / 2
            if best is None:
                scale = 1.0
            candidate = sheet if scale == 1.0 else sheet.resize(
                (max(1, int(sheet.width * scale)),
                 max(1, int(sheet.height * scale))),
                Image.Resampling.LANCZOS,
            )
            try:
                candidate.save(output, "PNG", optimize=True, compress_level=9)
                size = output.stat().st_size
                if size <= max_bytes:
                    best = {
                        "path": output,
                        "format": "PNG",
                        "size": size,
                        "quality": "Lossless",
                        "scale": scale,
                        "dimensions": candidate.size,
                        "columns": columns,
                        "rows": rows,
                    }
                    low = scale
                else:
                    high = scale
            finally:
                if candidate is not sheet:
                    candidate.close()
            if best is None and high <= 0.02:
                break
            if best is not None and high - low < 0.0001:
                break
        if best is None:
            raise RuntimeError(
                f"PNG contact sheet could not fit within the {max_bytes // 1024} KB limit."
            )
        return best
    finally:
        sheet.close()


def _frame_times(duration: float, count: int):
    # Keep frames away from the very first/last instant, where some videos
    # may contain black frames or incomplete transitions.
    return [duration * index / (count + 1) for index in range(1, count + 1)]


@app.on_message(filters.me & filters.command("ss", prefixes=P))
@jobs_job("Screenshot")
async def cmd_screenshot(client, msg: Message):
    dest = msg.chat.id
    args = (msg.text or "").split()
    source = msg.reply_to_message

    count = 1
    custom_time = None
    automatic = len(args) == 1
    if len(args) > 2:
        await edit_and_schedule(msg,
            f"Usage: reply to a video with `{P}ss`, `{P}ss <count>`, "
            f"or `{P}ss HH:MM:SS`."
        )
        return
    if len(args) == 2:
        if args[1].isdigit():
            count = int(args[1])
            if count < 1:
                await edit_and_schedule(msg,"Screenshot count must be at least 1.")
                return
        else:
            custom_time = _parse_timestamp(args[1])
            if custom_time is None:
                await edit_and_schedule(msg,
                    f"Invalid timestamp. Use `{P}ss 00:00:15` "
                    "or use a valid timestamp."
                )
                return

    if not source:
        await edit_and_schedule(msg,f"Reply to a video with `{P}ss`.")
        return

    media = get_media_info(source)
    if not media:
        await edit_and_schedule(msg,"The replied message does not contain a video.")
        return

    suffix = Path(media.get("name") or "").suffix.lower()
    mime = (media.get("mime") or "").lower()
    is_video = media.get("type") in ("video", "video_note", "animation")
    is_video_document = media.get("type") == "document" and (
        mime.startswith("video/") or suffix in VIDEO_EXTENSIONS
    )
    if not (is_video or is_video_document):
        await edit_and_schedule(msg,"Please reply to a video or a video file.")
        return

    size = int(media.get("size") or 0)
    if size and size > Config.MAX_DL_BYTES:
        await edit_and_schedule(msg,
            f"Video exceeds the configured download limit ({fmt_bytes(Config.MAX_DL_BYTES)})."
        )
        return

    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        await edit_and_schedule(msg,"❌ FFmpeg and FFprobe are not installed on this hosting environment.")
        return

    user_id = client.me.id
    active_phase = get_phase(user_id)
    if active_phase:
        await edit_and_schedule(msg,f"Another operation is already {active_phase}. Finish or cancel it first.")
        return

    work_dir = TEMP / f"screenshot_{msg.id}"
    input_suffix = suffix if suffix in VIDEO_EXTENSIONS else ".mp4"
    input_path = work_dir / f"source{input_suffix}"
    work_dir.mkdir(parents=True, exist_ok=True)

    # The original video and lossless PNG frames coexist until upload completes.
    free_disk = psutil.disk_usage(str(TEMP)).free
    # No fixed screenshot-count cap. Reserve an estimated 512 KiB per frame
    # so large requests fail early when available disk space is insufficient.
    frame_reserve = (36 if automatic else count) * 512 * 1024 if custom_time is None else 512 * 1024
    required = (size if size else 30 * 1024 * 1024) + max(
        20 * 1024 * 1024, frame_reserve
    )
    if free_disk < required:
        shutil.rmtree(work_dir, ignore_errors=True)
        await edit_and_schedule(msg,"❌ Not enough free disk space to process this video safely.")
        return

    await msg.delete()
    status = await client.send_message(dest, "⬇️ Downloading video for screenshots...")
    job_started_at = time.monotonic()
    process = None

    try:
        start_phase(user_id, "downloading")
        downloaded = await client.download_media(
            source,
            file_name=str(input_path),
            progress=progress_cb,
            progress_args=(status, time.time(), [0.0], "Download", "Video", user_id, client),
        )
        if is_cancelled(user_id):
            raise OperationCancelled()
        if not downloaded:
            raise RuntimeError("Telegram did not return a downloaded video.")
        input_path = Path(downloaded)
        if input_path.stat().st_size == 0:
            raise RuntimeError("The downloaded video is empty.")
        if is_cancelled(user_id):
            raise OperationCancelled()

        video_info = await _probe_video_info(ffprobe, input_path)
        duration = video_info["duration"]
        original_size = input_path.stat().st_size
        original_name = media.get("name") or input_path.name
        if automatic:
            if duration > 180:
                raise RuntimeError(
                    f"Automatic mode supports videos up to 3 minutes. This video is {duration:.1f} seconds."
                )
            timestamps = [float(second) for second in range(5, int(duration), 5)]
            if not timestamps:
                timestamps = [duration / 2]
        elif custom_time is not None:
            if custom_time >= duration:
                raise RuntimeError(
                    f"Timestamp is outside the video. Duration: {duration:.2f} seconds."
                )
            timestamps = [custom_time]
        else:
            timestamps = _frame_times(duration, count)

        set_phase(user_id, "extracting")
        extraction_note = (
            "One frame every 5 seconds." if automatic
            else "Frames are selected at evenly spaced points in the video."
        )
        await status.edit(
            f"🎞 Extracting {len(timestamps)} screenshot(s)...\n"
            f"{extraction_note}\n"
            "Send `.cancel` to stop."
        )

        images = []
        last_status_edit = 0.0
        for index, timestamp in enumerate(timestamps, 1):
            if is_cancelled(user_id):
                raise OperationCancelled()
            output_path = work_dir / f"frame_{index:02d}.png"
            process = await asyncio.create_subprocess_exec(
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-ss", f"{timestamp:.3f}", "-i", str(input_path),
                "-map", "0:v:0", "-frames:v", "1",
                "-fps_mode", "passthrough", "-f", "image2", str(output_path),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            communicate_task = asyncio.create_task(process.communicate())
            deadline = time.monotonic() + 45
            while not communicate_task.done():
                if is_cancelled(user_id):
                    process.kill()
                    await communicate_task
                    raise OperationCancelled()
                if time.monotonic() >= deadline:
                    process.kill()
                    await communicate_task
                    raise RuntimeError(f"FFmpeg timed out extracting frame {index}.")
                await asyncio.wait({communicate_task}, timeout=0.5)
            _, stderr = communicate_task.result()
            if process.returncode != 0 or not output_path.exists() or output_path.stat().st_size == 0:
                detail = stderr.decode(errors="replace").strip()[-250:]
                raise RuntimeError(
                    f"Could not extract frame {index}."
                    + (f" {detail}" if detail else "")
                )
            images.append(output_path)
            now = time.monotonic()
            if now - last_status_edit >= 4 or index == len(timestamps):
                last_status_edit = now
                percent = index / len(timestamps) * 100
                await status.edit(
                    f"🎞 Extracting screenshots...\n{make_bar(percent)} **{percent:.1f}%**\n"
                    f"Frames: {index}/{len(timestamps)}"
                )

        if is_cancelled(user_id):
            raise OperationCancelled()

        set_phase(user_id, "uploading")
        delivered = []

        if len(images) == 1:
            # Single-frame manual requests use a PNG capped at 100 KiB.
            set_phase(user_id, "preparing screenshot")
            single_limit = 100 * 1024
            await status.edit("🖼 Preparing PNG screenshot (100 KB maximum)...")
            image_path = images[0]
            with Image.open(image_path) as source_image:
                frame = source_image.convert("RGB")
            best_scale = None
            try:
                low, high = 0.02, 1.0
                best_size = None
                for _ in range(20):
                    scale = high if best_scale is None else (low + high) / 2
                    if best_scale is None:
                        scale = 1.0
                    candidate = frame if scale == 1.0 else frame.resize(
                        (max(1, int(frame.width * scale)),
                         max(1, int(frame.height * scale))),
                        Image.Resampling.LANCZOS,
                    )
                    try:
                        candidate.save(image_path, "PNG", optimize=True, compress_level=9)
                        size_now = image_path.stat().st_size
                        if size_now <= single_limit:
                            best_scale = scale
                            best_size = size_now
                            low = scale
                        else:
                            high = scale
                    finally:
                        if candidate is not frame:
                            candidate.close()
                    if best_scale is not None and high - low < 0.0001:
                        break
                    if best_scale is None and high <= 0.02:
                        break
                if best_scale is None:
                    raise RuntimeError("PNG screenshot could not fit within the 100 KB limit.")
            finally:
                frame.close()

            await status.edit(
                f"⬆️ Uploading PNG screenshot...\\n"
                f"📦 {fmt_bytes(best_size)} / 100 KB maximum"
            )
            sent = await client.send_document(
                dest, str(image_path),
                file_name="screenshot.png",
                caption=(
                    f"📸 PNG screenshot · {timestamps[0]:.2f}s\\n"
                    f"📦 {fmt_bytes(best_size)} / 100 KB maximum\\n"
                    f"📐 {Image.open(image_path).size[0]}×{Image.open(image_path).size[1]}"
                ),
                progress=progress_cb,
                progress_args=(status, time.time(), [0.0], "Upload",
                               "PNG screenshot", user_id, client),
            )
            if sent is None:
                raise RuntimeError("Telegram did not complete the PNG screenshot upload.")
            output_description = (
                f"One resized PNG screenshot, {fmt_bytes(best_size)}, maximum 100 KB."
            )
        else:
            # Automatic mode has its own 200 KiB cap. Manual requests use
            # 150 KiB (2–10 frames), 200 KiB (11–30), or 500 KiB (31+).
            sheet_limit = _contact_sheet_limit(len(images), automatic=automatic)
            limit_kb = sheet_limit // 1024
            set_phase(user_id, "building contact sheet")
            await status.edit(
                f"🧩 Building PNG contact sheet ({limit_kb} KB maximum)..."
            )
            sheet_result = await asyncio.to_thread(
                _create_png_contact_sheet, images, timestamps,
                work_dir / "contact_sheet.png", sheet_limit,
            )
            if is_cancelled(user_id):
                raise OperationCancelled()
            await status.edit(
                f"⬆️ Uploading PNG contact sheet...\n"
                f"📦 {fmt_bytes(sheet_result['size'])} / {limit_kb} KB maximum"
            )
            sent = await client.send_document(
                dest, str(sheet_result["path"]),
                file_name="screenshot_contact_sheet.png",
                caption=(
                    f"🧩 PNG contact sheet · {len(images)} frames\n"
                    f"📦 {fmt_bytes(sheet_result['size'])} / {limit_kb} KB maximum\n"
                    f"📐 {sheet_result['dimensions'][0]}×{sheet_result['dimensions'][1]} "
                    f"({int(sheet_result['scale'] * 100)}% scale)\n"
                    f"Grid: {sheet_result['columns']} columns × {sheet_result['rows']} rows\n"
                    "Every frame includes its timestamp and number."
                ),
                progress=progress_cb,
                progress_args=(status, time.time(), [0.0], "Upload",
                               "PNG contact sheet", user_id, client),
            )
            if sent is None:
                raise RuntimeError("Telegram did not complete the PNG contact-sheet upload.")
            delivered.append(sheet_result)
            output_description = (
                f"One PNG contact sheet, {fmt_bytes(sheet_result['size'])}, "
                f"maximum {limit_kb} KB."
            )

        await status.edit(
            f"✅ Done! Generated {len(images)} screenshot(s).\n{output_description}"
        )

        summary_text = _format_video_summary(
            original_name, original_size, video_info, images,
            time.monotonic() - job_started_at,
        )
        if len(images) == 1:
            summary_text += (
                "\n📨 Output: One PNG screenshot"
                f"\n📦 Screenshot size: {fmt_bytes(image_path.stat().st_size)} / 100 KB"
                f"\n📐 Screenshot dimensions: {Image.open(image_path).size[0]}×"
                f"{Image.open(image_path).size[1]}"
            )
        else:
            summary_text += (
                "\n📨 Output: One PNG contact sheet"
                f"\n📦 Contact sheet size: {fmt_bytes(delivered[0]['size'])} / {sheet_limit // 1024} KB"
                f"\n📐 Sheet dimensions: {delivered[0]['dimensions'][0]}×"
                f"{delivered[0]['dimensions'][1]}"
                f"\n🧩 Grid: {delivered[0]['columns']} columns × {delivered[0]['rows']} rows"
            )
        summary = await client.send_message(dest, summary_text)
        schedule_message_delete(summary)
        await asyncio.sleep(4)
        await status.delete()

    except OperationCancelled:
        if process and process.returncode is None:
            process.kill()
            await process.wait()
        try:
            await status.edit("🛑 Screenshot extraction cancelled.")
            await asyncio.sleep(3)
            await status.delete()
        except Exception:
            pass
    except Exception as exc:
        try:
            await status.edit(f"❌ Screenshot failed: `{str(exc)[:700]}`")
        except Exception:
            pass
    finally:
        schedule_message_delete(status, delay=3 * 60 * 60)
        clear(user_id)
        shutil.rmtree(work_dir, ignore_errors=True)
