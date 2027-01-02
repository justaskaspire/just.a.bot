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
DOWNLOAD_URL = "https://speed.cloudflare.com/__down?bytes=20000000"
UPLOAD_URL = "https://speed.cloudflare.com/__up"
PING_URL = "https://www.cloudflare.com/cdn-cgi/trace"
DOWNLOAD_BYTES = 20_000_000
UPLOAD_BYTES = 5_000_000
PING_COUNT = 5
TIMEOUT = aiohttp.ClientTimeout(total=75, connect=15)


def _speed(byte_count: int, seconds: float) -> str:
    if seconds <= 0:
        return "—"
    return f"{byte_count / seconds / 1_000_000:.2f} MB/s"


@app.on_message(filters.me & filters.command("dltest", prefixes=P))
@jobs_job("InstaBox speed test")
async def cmd_dltest(client, msg: Message):
    status = await msg.edit(
        "🚀 <b>InstaBox Speed Test</b>\n\n"
        "📡 Measuring latency…"
    )
    headers = {"User-Agent": "just.a.bot-speedtest/1.0"}
    connector = aiohttp.TCPConnector(limit=2, ttl_dns_cache=300)

    try:
        async with aiohttp.ClientSession(
            timeout=TIMEOUT, connector=connector, headers=headers
        ) as session:
            # Five small requests. Report the median to reduce one-off spikes.
            ping_samples = []
            for _ in range(PING_COUNT):
                started = time.perf_counter()
                async with session.get(PING_URL) as response:
                    response.raise_for_status()
                    await response.read()
                ping_samples.append((time.perf_counter() - started) * 1000)

            ping_ms = statistics.median(ping_samples)
            await status.edit(
                "🚀 <b>InstaBox Speed Test</b>\n\n"
                f"📡 Latency: {ping_ms:.0f} ms\n"
                "⬇️ Testing download speed…"
            )

            downloaded = 0
            started = time.perf_counter()
            async with session.get(DOWNLOAD_URL) as response:
                response.raise_for_status()
                async for chunk in response.content.iter_chunked(256 * 1024):
                    downloaded += len(chunk)
            download_seconds = time.perf_counter() - started
            if downloaded == 0:
                raise RuntimeError("The speed-test server returned no download data.")

            await status.edit(
                "🚀 <b>InstaBox Speed Test</b>\n\n"
                f"📡 Latency: {ping_ms:.0f} ms\n"
                f"⬇️ Download: {_speed(downloaded, download_seconds)}\n"
                "⬆️ Testing upload speed…"
            )

            payload = b"0" * UPLOAD_BYTES
            started = time.perf_counter()
            async with session.post(UPLOAD_URL, data=payload) as response:
                response.raise_for_status()
                await response.read()
            upload_seconds = time.perf_counter() - started

            total_seconds = sum(ping_samples) / 1000 + download_seconds + upload_seconds
            result = (
                "🚀 <b>InstaBox Speed Test</b>\n\n"
                f"⬇️ Download: <b>{_speed(downloaded, download_seconds)}</b>\n"
                f"⬆️ Upload: <b>{_speed(UPLOAD_BYTES, upload_seconds)}</b>\n"
                f"📡 Latency: <b>{ping_ms:.0f} ms</b> (median of {PING_COUNT})\n"
                f"📦 Tested: {downloaded / 1_000_000:.1f} MB down, "
                f"{UPLOAD_BYTES / 1_000_000:.1f} MB up\n"
                f"⏱️ Test time: {total_seconds:.1f} sec"
            )
            await status.edit(result)
    except asyncio.TimeoutError:
        await status.edit("❌ <b>Speed test timed out.</b> InstaBox's connection or the test server did not respond in time.")
    except aiohttp.ClientError as exc:
        detail = str(exc).replace("<", "").replace(">", "")[:220]
        await status.edit(f"❌ <b>Speed test failed.</b>\n<code>{detail or type(exc).__name__}</code>")
    except Exception as exc:
        detail = str(exc).replace("<", "").replace(">", "")[:220]
        await status.edit(f"❌ <b>Speed test failed.</b>\n<code>{detail or type(exc).__name__}</code>")
    finally:
        schedule_message_delete(status, delay=3 * 60 * 60)
