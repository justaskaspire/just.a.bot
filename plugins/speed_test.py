"""Measure the InstaBox host's internet download, upload and latency."""
import asyncio
import statistics
import time

import aiohttp
from pyrogram import filters
from pyrogram.types import Message

from bot import app
from config import Config
from utils.jobs import jobs_job
from utils.message_cleanup import schedule_message_delete

P = Config.CMD_PREFIX
DOWNLOAD_BYTES = 100_000_000
UPLOAD_BYTES = 100_000_000
DOWNLOAD_URL = f"https://speed.cloudflare.com/__down?bytes={DOWNLOAD_BYTES}"
UPLOAD_URL = "https://speed.cloudflare.com/__up"
PING_URL = "https://www.cloudflare.com/cdn-cgi/trace"
PING_COUNT = 5
CHUNK_SIZE = 256 * 1024
TIMEOUT = aiohttp.ClientTimeout(total=300, connect=20)


def _rates(byte_count: int, seconds: float) -> str:
    if seconds <= 0:
        return "—"
    bytes_per_second = byte_count / seconds
    return f"{bytes_per_second / 1_000_000:.2f} MB/s · {bytes_per_second * 8 / 1_000_000:.1f} Mbps"


def _progress(stage: str, transferred: int, total: int, started: float) -> str:
    elapsed = max(time.perf_counter() - started, 0.001)
    percent = min(100, int(transferred * 100 / total))
    return (
        f"{stage} · {percent}%\n"
        f"⚡ {_rates(transferred, elapsed)}\n"
        f"📦 {transferred / 1_000_000:.1f} / {total / 1_000_000:.0f} MB · "
        f"⏱️ {elapsed:.0f}s"
    )


async def _edit_progress(status: Message, text: str) -> None:
    try:
        await status.edit(
            "🚀 <b>InstaBox Speed Test</b>\n\n" + text
        )
    except Exception:
        # A progress edit must not interrupt the network test.
        pass


@app.on_message(filters.me & filters.command("dltest", prefixes=P))
@jobs_job("InstaBox speed test")
async def cmd_dltest(client, msg: Message):
    status = await msg.edit(
        "🚀 <b>InstaBox Speed Test</b>\n\n📡 Measuring latency…"
    )
    headers = {\n        "User-Agent": "just.a.bot-speedtest/1.0",\n        "Referer": "https://speed.cloudflare.com/",\n        "Origin": "https://speed.cloudflare.com",\n    }
    connector = aiohttp.TCPConnector(limit=2, ttl_dns_cache=300)

    try:
        async with aiohttp.ClientSession(
            timeout=TIMEOUT, connector=connector, headers=headers
        ) as session:
            ping_samples = []
            for _ in range(PING_COUNT):
                started = time.perf_counter()
                async with session.get(PING_URL) as response:
                    response.raise_for_status()
                    await response.read()
                ping_samples.append((time.perf_counter() - started) * 1000)

            ping_ms = statistics.median(ping_samples)
            jitter_ms = statistics.pstdev(ping_samples) if len(ping_samples) > 1 else 0.0

            downloaded = 0
            started = time.perf_counter()
            last_update = started
            await _edit_progress(
                status,
                f"📡 Latency: {ping_ms:.0f} ms · Jitter: {jitter_ms:.0f} ms\n"
                + _progress("⬇️ Downloading", 0, DOWNLOAD_BYTES, started),
            )
            async with session.get(DOWNLOAD_URL) as response:
                response.raise_for_status()
                async for chunk in response.content.iter_chunked(CHUNK_SIZE):
                    downloaded += len(chunk)
                    now = time.perf_counter()
                    if now - last_update >= 1:
                        await _edit_progress(
                            status,
                            f"📡 Latency: {ping_ms:.0f} ms · Jitter: {jitter_ms:.0f} ms\n"
                            + _progress("⬇️ Downloading", downloaded, DOWNLOAD_BYTES, started),
                        )
                        last_update = now
            download_seconds = time.perf_counter() - started
            if downloaded == 0:
                raise RuntimeError("The speed-test server returned no download data.")

            uploaded = 0
            upload_started = time.perf_counter()
            last_update = upload_started

            async def upload_chunks():
                nonlocal uploaded, last_update
                remaining = UPLOAD_BYTES
                chunk = b"0" * CHUNK_SIZE
                while remaining:
                    piece_size = min(CHUNK_SIZE, remaining)
                    piece = chunk[:piece_size]
                    yield piece
                    uploaded += piece_size
                    remaining -= piece_size
                    now = time.perf_counter()
                    if now - last_update >= 1:
                        await _edit_progress(
                            status,
                            f"📡 Latency: {ping_ms:.0f} ms · Jitter: {jitter_ms:.0f} ms\n"
                            + _progress("⬆️ Uploading", uploaded, UPLOAD_BYTES, upload_started),
                        )
                        last_update = now

            await _edit_progress(
                status,
                f"📡 Latency: {ping_ms:.0f} ms · Jitter: {jitter_ms:.0f} ms\n"
                + _progress("⬆️ Uploading", 0, UPLOAD_BYTES, upload_started),
            )
            async with session.post(UPLOAD_URL, data=upload_chunks()) as response:
                response.raise_for_status()
                await response.read()
            upload_seconds = time.perf_counter() - upload_started

            total_seconds = sum(ping_samples) / 1000 + download_seconds + upload_seconds
            result = (
                "🚀 <b>InstaBox Speed Test</b>\n\n"
                f"⬇️ Download: <b>{_rates(downloaded, download_seconds)}</b>\n"
                f"⬆️ Upload: <b>{_rates(uploaded, upload_seconds)}</b>\n"
                f"📡 Latency: <b>{ping_ms:.0f} ms</b> (median of {PING_COUNT})\n"
                f"〰️ Jitter: <b>{jitter_ms:.1f} ms</b> (ping standard deviation)\n"
                f"📦 Tested: {downloaded / 1_000_000:.0f} MB down, "
                f"{uploaded / 1_000_000:.0f} MB up\n"
                f"⏱️ Test time: {total_seconds:.1f} sec"
            )
            await status.edit(result)
    except asyncio.TimeoutError:
        await status.edit(
            "❌ <b>Speed test timed out.</b> InstaBox's connection or the test server did not respond in time."
        )
    except aiohttp.ClientError as exc:
        detail = str(exc).replace("<", "").replace(">", "")[:220]
        await status.edit(
            f"❌ <b>Speed test failed.</b>\n<code>{detail or type(exc).__name__}</code>"
        )
    except Exception as exc:
        detail = str(exc).replace("<", "").replace(">", "")[:220]
        await status.edit(
            f"❌ <b>Speed test failed.</b>\n<code>{detail or type(exc).__name__}</code>"
        )
    finally:
        schedule_message_delete(status, delay=3 * 60 * 60)
