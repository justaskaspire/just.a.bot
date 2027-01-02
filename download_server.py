"""Token-protected HTTPS file hosting for Telegram .dl downloads."""
import asyncio, html, json, logging, os, secrets, time
from pathlib import Path
from urllib.parse import quote
from aiohttp import web

log = logging.getLogger(__name__)
DOWNLOAD_DIR = Path(os.getenv("DL_STORAGE_DIR", "downloads")).resolve()
INDEX_PATH = DOWNLOAD_DIR / ".tokens.json"
PUBLIC_BASE_URL = os.getenv("DL_PUBLIC_BASE_URL", "https://3000-agrmfhhdavltisppdaw2jvlrfu.instabox.tech").rstrip("/")
HOST = os.getenv("DL_SERVER_HOST", "0.0.0.0")
PORT = int(os.getenv("DL_SERVER_PORT", "3000"))
DEFAULT_TTL = 86400
_tokens = {}
_runner = None
_cleanup_task = None
_ready = False

def _save_index():
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        DOWNLOAD_DIR.chmod(0o700)
    except OSError:
        pass
    temp = INDEX_PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(_tokens), encoding="utf-8")
    temp.replace(INDEX_PATH)
    try:
        INDEX_PATH.chmod(0o600)
    except OSError:
        pass

def _load_index():
    global _tokens
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        DOWNLOAD_DIR.chmod(0o700)
    except OSError:
        pass
    try:
        data = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}

    now = time.time()
    valid, root = {}, DOWNLOAD_DIR.resolve()
    for token, item in data.items() if isinstance(data, dict) else []:
        try:
            original_path = Path(item["path"])
            if original_path.is_symlink():
                continue
            path = original_path.resolve()
            expires = float(item["expires"])
            if path.parent != root or not path.is_file():
                continue
            if expires <= now:
                path.unlink(missing_ok=True)
                continue
            if len(token) >= 32:
                valid[token] = {
                    "path": str(path),
                    "name": str(item["name"]),
                    "mime": str(item.get("mime") or "application/octet-stream"),
                    "expires": expires,
                }
        except (KeyError, TypeError, ValueError, OSError):
            continue

    _tokens = valid
    valid_paths = {Path(item["path"]) for item in valid.values()}
    stale_before = now - DEFAULT_TTL
    for candidate in DOWNLOAD_DIR.iterdir():
        if candidate.name in {INDEX_PATH.name, INDEX_PATH.with_suffix(".tmp").name}:
            continue
        try:
            if (
                candidate.is_file()
                and not candidate.is_symlink()
                and candidate.resolve() not in valid_paths
                and candidate.stat().st_mtime < stale_before
            ):
                candidate.unlink()
        except OSError:
            continue
    _save_index()

def register_download(path, filename, mime="application/octet-stream", ttl=DEFAULT_TTL):
    original_path = Path(path)
    if original_path.is_symlink():
        raise ValueError("Symbolic-link downloads are not accepted.")
    file_path = original_path.resolve()
    if file_path.parent != DOWNLOAD_DIR or not file_path.is_file():
        raise ValueError("Download file is outside the managed download directory.")
    try:
        file_path.chmod(0o600)
    except OSError:
        pass
    token = secrets.token_urlsafe(32)
    _tokens[token] = {"path": str(file_path), "name": str(filename), "mime": str(mime), "expires": time.time() + int(ttl)}
    _save_index()
    return token

def make_download_url(token):
    return f"{PUBLIC_BASE_URL}/d/{token}"

def server_ready():
    return _ready

async def _health(_request):
    return web.Response(text="ok", content_type="text/plain")

def _get_download_item(token):
    item = _tokens.get(token)
    if not item:
        raise web.HTTPNotFound(text="This download link is invalid or expired.")
    path = Path(item["path"])
    if item["expires"] <= time.time() or not path.is_file() or path.is_symlink():
        _tokens.pop(token, None)
        _save_index()
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        raise web.HTTPNotFound(text="This download link is invalid or expired.")
    return item, path


def _preview_markup(token, mime, filename):
    preview_url = f"/file/{token}"
    escaped_name = html.escape(filename)
    if mime.startswith("image/"):
        return f'<img class="preview-image" src="{preview_url}" alt="{escaped_name}">'
    if mime.startswith("video/"):
        return f'<video class="preview-video" src="{preview_url}" controls playsinline preload="metadata">Your browser does not support video preview.</video>'
    if mime == "application/pdf":
        return f'<iframe class="preview-pdf" src="{preview_url}" title="{escaped_name}"></iframe>'
    return '<div class="file-icon" aria-hidden="true">FILE</div>'


async def _download(request):
    token = request.match_info.get("token", "")
    item, _path = _get_download_item(token)
    filename = html.escape(str(item["name"]))
    mime = str(item.get("mime") or "application/octet-stream")
    preview = _preview_markup(token, mime, str(item["name"]))
    download_url = f"/file/{token}?download=1"
    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark light">
<title>{filename} · Download</title>
<style>
:root {{ color-scheme: dark; font-family: system-ui, -apple-system, sans-serif; background: #101318; color: #f4f6fa; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 22px; }}
.card {{ width: min(100%, 620px); background: #1b2029; border: 1px solid #303846; border-radius: 18px; padding: 22px; box-shadow: 0 18px 55px #0006; }}
h1 {{ font-size: 20px; line-height: 1.35; overflow-wrap: anywhere; margin: 0 0 8px; }}
.meta {{ color: #aab4c3; font-size: 13px; margin-bottom: 18px; }}
.preview {{ min-height: 130px; display: grid; place-items: center; overflow: hidden; border-radius: 12px; background: #0c0f14; margin-bottom: 20px; }}
.preview-image, .preview-video {{ display: block; max-width: 100%; max-height: 65vh; object-fit: contain; }}
.preview-video {{ width: 100%; }}
.preview-pdf {{ width: 100%; height: 65vh; border: 0; background: white; }}
.file-icon {{ color: #aab4c3; font-weight: 700; letter-spacing: 2px; padding: 55px; }}
.download {{ display: block; width: 100%; padding: 14px 18px; border-radius: 11px; background: #3478f6; color: white; text-align: center; text-decoration: none; font-weight: 700; }}
.hint {{ color: #aab4c3; text-align: center; font-size: 12px; margin: 13px 0 0; }}
</style>
</head>
<body>
<main class="card">
<h1>{filename}</h1>
<div class="meta">{html.escape(mime)} · Link expires in 24 hours</div>
<section class="preview">{preview}</section>
<a class="download" href="{download_url}" download>Download file</a>
<p class="hint">Nothing downloads until you press the button.</p>
</main>
</body>
</html>"""
    return web.Response(
        text=page,
        content_type="text/html",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


async def _serve_file(request):
    token = request.match_info.get("token", "")
    item, path = _get_download_item(token)
    filename = quote(str(item["name"]), safe="")
    disposition = "attachment" if request.query.get("download") == "1" else "inline"
    headers = {
        "Content-Type": item.get("mime") or "application/octet-stream",
        "Content-Disposition": f"{disposition}; filename=download; filename*=UTF-8''{filename}",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
    }
    return web.FileResponse(path, headers=headers)

async def _cleanup_loop():
    while True:
        await asyncio.sleep(300)
        now = time.time()
        expired = [token for token, item in _tokens.items() if item["expires"] <= now]
        for token in expired:
            item = _tokens.pop(token, None)
            if item:
                try:
                    Path(item["path"]).unlink(missing_ok=True)
                except OSError:
                    log.warning("Could not remove expired download file: %s", item["path"])
        if expired:
            _save_index()

async def start_download_server():
    global _runner, _cleanup_task, _ready
    if _runner is not None:
        return
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    _load_index()
    app = web.Application()
    app.router.add_get("/health", _health)
    app.router.add_get("/d/{token}", _download)
    app.router.add_get("/file/{token}", _serve_file)
    _runner = web.AppRunner(app, access_log=None)
    await _runner.setup()
    try:
        await web.TCPSite(_runner, HOST, PORT).start()
    except Exception:
        await _runner.cleanup()
        _runner = None
        log.exception("Could not start .dl server on %s:%s", HOST, PORT)
        return
    _ready = True
    _cleanup_task = asyncio.create_task(_cleanup_loop(), name="download-link-cleanup")
    log.info(".dl server listening on %s:%s", HOST, PORT)

async def stop_download_server():
    global _runner, _cleanup_task, _ready
    _ready = False
    if _cleanup_task:
        _cleanup_task.cancel()
        await asyncio.gather(_cleanup_task, return_exceptions=True)
        _cleanup_task = None
    if _runner:
        await _runner.cleanup()
        _runner = None
