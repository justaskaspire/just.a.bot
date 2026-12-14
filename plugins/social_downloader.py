"""Download public, non-DRM YouTube, Instagram and TikTok media with yt-dlp.

Usage:
  .dl <url>          Download video (up to 720p)
  .dl <url> audio    Extract MP3 audio
  .dl <Instagram/TikTok URL> photo  Download photo posts

Downloads are temporary, serialized, and size-limited for small hosting plans.
"""
import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse

from pyrogram import filters
from pyrogram.types import Message
from utils.cancel_state import OperationCancelled, is_cancelled, start_phase

from bot import app
from utils.resource_monitor import storage_headroom_bytes
from utils.jobs import jobs_job
from utils.status import update_status
from config import Config
from utils.progress import fmt_bytes, fmt_eta, progress_cb, make_bar, safe_edit

P = Config.CMD_PREFIX
TEMP = Path("temp")
TEMP.mkdir(exist_ok=True)

MAX_MEDIA_BYTES = 140 * 1024 * 1024
MIN_FREE_BYTES = 100 * 1024 * 1024
DOWNLOAD_LOCK = asyncio.Lock()
ALLOWED_HOSTS = ("youtube.com", "youtu.be", "instagram.com", "tiktok.com")
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MEDIA_EXTENSIONS = {
    ".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi",
    ".mp3", ".m4a", ".aac", ".wav", ".flac", ".opus", ".ogg",
}
MAX_PHOTOS = 10


def _validate_url(raw_url: str) -> str:
    parsed = urlparse(raw_url.strip())
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme not in ("http", "https") or not host:
        raise ValueError("Please provide a valid http(s) URL.")
    if not any(host == domain or host.endswith("." + domain) for domain in ALLOWED_HOSTS):
        raise ValueError("Supported platforms: YouTube, Instagram and TikTok.")
    if parsed.username or parsed.password:
        raise ValueError("URLs containing login credentials are not accepted.")
    return raw_url.strip()


def _reject_drm(info, *, incomplete=False):
    """Reject extractor metadata explicitly identifying DRM-protected media."""
    if info and info.get("has_drm") is True:
        return "DRM-protected media is not supported; this downloader only handles accessible, non-DRM media."
    return None


def _instagram_cookie_file(work_dir: Path):
    """Return (cookie path, owned-by-this-job) without placing secrets in the media folder."""
    configured_path = os.getenv("INSTAGRAM_COOKIES_FILE", "").strip()
    if configured_path:
        cookie_path = Path(configured_path).expanduser()
        if not cookie_path.is_file():
            raise RuntimeError("INSTAGRAM_COOKIES_FILE is set, but the file does not exist on the host.")
        return cookie_path, False
    cookie_text = os.getenv("INSTAGRAM_COOKIES", "").strip()
    if not cookie_text:
        return None, False
    first_line = next((line.strip() for line in cookie_text.splitlines() if line.strip()), "")
    if not first_line.startswith("#"):
        raise RuntimeError("INSTAGRAM_COOKIES must contain a Netscape-format cookies.txt export. A raw sessionid or browser cookie header is not enough.")
    fd, filename = tempfile.mkstemp(prefix="justabot_instagram_", suffix=".cookies")
    cookie_path = Path(filename)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as cookie_file:
            cookie_file.write(cookie_text + "\n")
        cookie_path.chmod(0o600)
    except Exception:
        cookie_path.unlink(missing_ok=True)
        raise
    return cookie_path, True


def _download_photos_sync(url: str, work_dir: Path, platform: str):
    import subprocess
    # gallery-dl is only needed for photo mode.
    if platform == "instagram":
        options = ["--option", "extractor.instagram.videos=false"]
        cookie_path, cleanup_cookie = _instagram_cookie_file(work_dir)
    else:
        options = ["--option", "extractor.tiktok.photos=true", "--option", "extractor.tiktok.videos=false",
                   "--option", "extractor.tiktok.audio=false"]
        cookie_path, cleanup_cookie = None, False
    command = [sys.executable, "-m", "gallery_dl", "--config-ignore", "--no-colors",
               "--directory", str(work_dir.resolve()), "--range", f"1-{MAX_PHOTOS}"]
    if cookie_path:
        command.extend(["--cookies", str(cookie_path)])
    command.extend([*options, url])
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
    finally:
        if cleanup_cookie and cookie_path:
            cookie_path.unlink(missing_ok=True)
    files = sorted((p for p in work_dir.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS),
                   key=lambda p: p.name)
    if result.returncode != 0:
        details = (result.stderr or result.stdout or "gallery-dl returned no details").strip()
        lowered = details.lower()
        if platform == "instagram" and any(marker in lowered for marker in ("401", "unauthorized", "login required", "login page", "challenge")):
            if cookie_path:
                raise RuntimeError("Instagram rejected the configured session. The cookies may be expired, invalid, or blocked.")
            raise RuntimeError("Instagram requires authentication or is blocking access. Configure a valid Netscape cookies.txt as INSTAGRAM_COOKIES; never put cookies in GitHub or chat.")
        if files:
            raise RuntimeError(f"gallery-dl stopped after downloading {len(files)} partial image(s); the incomplete set was not uploaded. " + details[-500:])
        raise RuntimeError(details[-700:])
    if not files:
        raise RuntimeError(f"gallery-dl found no {platform.title()} photos. The post may be private, login-restricted, unavailable, or blocked.")
    files = files[:MAX_PHOTOS]
    total_size = sum(p.stat().st_size for p in files)
    if total_size > MAX_MEDIA_BYTES:
        raise RuntimeError(f"Photo set is {fmt_bytes(total_size)}; the limit is {fmt_bytes(MAX_MEDIA_BYTES)}.")
    return [str(p) for p in files]


def _download_sync(url: str, work_dir: Path, mode: str, state: dict):
    # Heavy downloader modules are imported only when a download job starts.
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError

    def hook(data):
        if state.get("cancelled"):
            raise DownloadError("Download cancelled by user.")
        state["status"] = data.get("status", state.get("status", "downloading"))
        state["downloaded"] = int(data.get("downloaded_bytes") or 0)
        state["total"] = int(data.get("total_bytes") or data.get("total_bytes_estimate") or 0)
        state["speed"] = float(data.get("speed") or 0)
        state["eta"] = data.get("eta")
        state["filename"] = Path(data.get("filename") or "").name

    def drm_filter(info, *, incomplete=False):
        return _reject_drm(info, incomplete=incomplete)

    options = {
        "outtmpl": str(work_dir / "%(title).70s-%(id)s.%(ext)s"),
        "noplaylist": mode != "photo", "quiet": True, "no_warnings": True, "no_color": True,
        "ignoreerrors": False, "retries": 2, "fragment_retries": 2, "socket_timeout": 20,
        "concurrent_fragment_downloads": 1, "max_filesize": MAX_MEDIA_BYTES, "overwrites": True,
        "cachedir": False, "progress_hooks": [hook], "restrictfilenames": True,
        "match_filter": drm_filter,
    }
    if mode == "audio":
        options.update({"format": "bestaudio/best", "postprocessors": [{
            "key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "128"}]})
    else:
        options.update({"format": "bv*[height<=1280][width<=1280][ext=mp4]+ba[ext=m4a]/b[height<=1280][width<=1280][ext=mp4]/best[height<=1280][width<=1280]/best",
                        "merge_output_format": "mp4"})
    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=True)
        if not info:
            raise RuntimeError("The platform did not return downloadable media.")
        state["title"] = info.get("title") or "Downloaded media"
        state["status"] = "finished"
    files = [p for p in work_dir.iterdir() if p.is_file() and p.suffix.lower() in MEDIA_EXTENSIONS and p.stat().st_size > 0]
    if not files:
        raise RuntimeError("The downloader finished but produced no media file.")
    output = max(files, key=lambda p: p.stat().st_mtime)
    if output.stat().st_size > MAX_MEDIA_BYTES:
        raise RuntimeError(f"Downloaded file is {fmt_bytes(output.stat().st_size)}; the limit is {fmt_bytes(MAX_MEDIA_BYTES)}.")
    return str(output)


def _progress_text(state: dict, started: float, mode: str) -> str:
    current = int(state.get("downloaded") or 0)
    total = int(state.get("total") or 0)
    pct = min(99.9, current / total * 100) if total else 0.0
    elapsed = max(0, time.monotonic() - started)
    speed = float(state.get("speed") or 0)
    eta_value = state.get("eta")
    eta = int(eta_value) if eta_value is not None else (int((total - current) / speed) if total and speed > 0 else 0)
    size_line = f"{fmt_bytes(current)} / {fmt_bytes(total)}" if total else f"{fmt_bytes(current)} downloaded"
    title = state.get("title") or state.get("filename") or "Preparing media…"
    phase = {"audio": "Extracting MP3", "photo": "Downloading Instagram photo(s)"}.get(mode, "Downloading video")
    if state.get("status") == "finished":
        phase = "Preparing upload"
    return (f"**{phase}**\n{title[:90]}\n\n{make_bar(pct)} **{pct:.1f}%**\n"
            f"📦 Size: {size_line}\n🚀 Speed: {fmt_bytes(speed)}/s\n⏳ ETA: ~{fmt_eta(eta)}\n"
            f"⏱️ Elapsed: {fmt_eta(elapsed)}\n\nLimit: {fmt_bytes(MAX_MEDIA_BYTES)}")


@app.on_message(filters.me & filters.command("dl", prefixes=P))
@jobs_job("Social download")
async def cmd_social_download(client, msg: Message):
    from yt_dlp.utils import DownloadError

    args = (msg.text or "").split()
    if len(args) < 2:
        await msg.edit(f"**Social media downloader**\n\nUsage: `{P}dl <url>` — video; Instagram /p/ auto-detects photos\n"
                       f"`{P}dl <url> audio` — MP3 audio\n`{P}dl <Instagram/TikTok url> photo` — photo(s)\n\n"
                       "Supported: YouTube, Instagram and TikTok. DRM-protected media is not supported.")
        return
    try:
        url = _validate_url(args[1])
    except ValueError as exc:
        await msg.edit(f"❌ {exc}")
        return
    host = (urlparse(url).hostname or "").lower()
    path = urlparse(url).path.lower()
    auto_instagram_post = len(args) < 3 and host.endswith("instagram.com") and path.startswith("/p/")
    mode = args[2].lower() if len(args) > 2 else "video"
    if auto_instagram_post:
        mode = "photo"
    if mode not in ("video", "audio", "photo"):
        await msg.edit(f"Usage: `{P}dl <url> [audio|photo]`")
        return
    if mode == "video" and "/photo/" in path:
        mode = "photo"
    if mode == "photo" and not any(domain in host for domain in ("instagram.com", "tiktok.com")):
        await msg.edit("❌ Photo mode supports Instagram and TikTok links.")
        return
    if DOWNLOAD_LOCK.locked():
        await msg.edit("⏳ Another social-media download is running. Please try again shortly.")
        return
    free = storage_headroom_bytes()
    if free < MIN_FREE_BYTES:
        await msg.edit(f"❌ Not enough free disk space to start.\nFree now: {fmt_bytes(free)}\nRequired reserve: {fmt_bytes(MIN_FREE_BYTES)}")
        return
    work_dir = TEMP / f"social_{msg.id}"
    work_dir.mkdir(parents=True, exist_ok=True)
    state = {"status": "starting", "downloaded": 0, "total": 0, "speed": 0}
    started = time.monotonic()
    status = await msg.edit("🔎 Checking link and preparing download…")
    user_id = client.me.id
    await update_status(msg, "🔎 Checking social-media link", f"Preparing {mode} download from {host}.")
    start_phase(user_id, "downloading")
    try:
        async with DOWNLOAD_LOCK:
            await update_status(msg, "📥 Downloading from social platform", "Retrieving the requested media.")
            free = storage_headroom_bytes()
            if free < MIN_FREE_BYTES:
                raise RuntimeError(f"Only {fmt_bytes(free)} disk space is free; need a {fmt_bytes(MIN_FREE_BYTES)} reserve.")
            if mode == "photo":
                task = asyncio.create_task(asyncio.to_thread(_download_photos_sync, url, work_dir, "tiktok" if "tiktok.com" in host else "instagram"))
                last_status_edit = 0.0
                while not task.done():
                    await asyncio.sleep(0.5)
                    if is_cancelled(user_id):
                        state["cancelled"] = True
                    now = time.monotonic()
                    if now - last_status_edit >= 5:
                        last_status_edit = now
                        current = [p for p in work_dir.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS]
                        await safe_edit(status, f"**Downloading social-media photos**\n📸 Images: {len(current)}/{MAX_PHOTOS} detected\n📦 Downloaded: {fmt_bytes(sum(p.stat().st_size for p in current))}\n⏱️ Elapsed: {fmt_eta(now-started)}")
                result = await task
            else:
                task = asyncio.create_task(asyncio.to_thread(_download_sync, url, work_dir, mode, state))
                last_status_edit = 0.0
                while not task.done():
                    await asyncio.sleep(0.5)
                    if is_cancelled(user_id):
                        state["cancelled"] = True
                    now = time.monotonic()
                    if now - last_status_edit >= 5:
                        last_status_edit = now
                        await safe_edit(status, _progress_text(state, started, mode))
                try:
                    result = await task
                except DownloadError as exc:
                    if state.get("cancelled"):
                        raise OperationCancelled() from exc
                    raise
            elapsed = time.monotonic() - started
            if mode == "photo":
                outputs = [Path(item) for item in result]
                total_size = sum(item.stat().st_size for item in outputs)
                await safe_edit(status, f"⬆️ Uploading {len(outputs)} photo(s)…\n📦 Total size: {fmt_bytes(total_size)}\n⏱️ Elapsed: {fmt_eta(elapsed)}")
                platform_name = "TikTok" if "tiktok.com" in host else "Instagram"
                start_phase(user_id, "uploading")
                for index, photo in enumerate(outputs, 1):
                    if is_cancelled(user_id):
                        raise OperationCancelled()
                    sent = await client.send_photo(msg.chat.id, str(photo), caption=f"📸 {platform_name} photo {index}/{len(outputs)}",
                        progress=progress_cb, progress_args=(status, time.time(), [0.0], "Upload", f"Photo {index}/{len(outputs)}", user_id, client))
                    if is_cancelled(user_id):
                        raise OperationCancelled()
                    if sent is None:
                        raise RuntimeError("Telegram did not complete a photo upload.")
                await safe_edit(status, f"✅ **{platform_name} photo download completed**\nPhotos: **{len(outputs)}**\nTotal size: **{fmt_bytes(total_size)}**\nTotal time: **{fmt_eta(time.monotonic()-started)}**")
                return
            output = Path(result)
            size = output.stat().st_size
            await safe_edit(status, f"⬆️ Uploading…\n📦 File size: {fmt_bytes(size)}\n⏱️ Elapsed: {fmt_eta(elapsed)}")
            caption = f"{'🎵 **Social media audio**' if mode == 'audio' else '🎬 **Social media video**'}\nSize: {fmt_bytes(size)}"
            start_phase(user_id, "uploading")
            upload_args = (status, time.time(), [0.0], "Upload", output.name, user_id, client)
            if mode == "audio":
                sent = await client.send_audio(msg.chat.id, str(output), caption=caption, progress=progress_cb, progress_args=upload_args)
            else:
                sent = await client.send_video(msg.chat.id, str(output), caption=caption, supports_streaming=True, progress=progress_cb, progress_args=upload_args)
            if is_cancelled(user_id):
                raise OperationCancelled()
            if sent is None:
                raise RuntimeError("Telegram did not complete the upload.")
            await safe_edit(status, f"✅ **Download completed**\nFile: `{output.name[:80]}`\nSize: **{fmt_bytes(size)}**\nTotal time: **{fmt_eta(time.monotonic()-started)}**")
    except OperationCancelled:
        await safe_edit(status, "🛑 **Download cancelled.**")
    except Exception as exc:
        error = str(exc).replace("`", "'")
        if "max-filesize" in error.lower() or "file is larger than" in error.lower():
            error = f"Media exceeds the {fmt_bytes(MAX_MEDIA_BYTES)} download limit."
        elif "sign in" in error.lower() or "cookies" in error.lower():
            error = "This post requires sign-in or cookies. Login-protected downloads are not enabled."
        elif "javascript" in error.lower() or "challenge" in error.lower():
            error = "The platform's download check could not be completed. YouTube may require an updated JavaScript runtime or extractor."
        await safe_edit(status, f"❌ **Download failed**\n`{error[:500]}`")
        raise
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
