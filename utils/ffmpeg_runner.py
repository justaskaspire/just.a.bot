"""Shared asynchronous FFmpeg execution and cleanup helpers."""
import asyncio
import time

from utils.cancel_state import OperationCancelled, is_cancelled


async def stop_process(process, grace_seconds=3):
    """Terminate a child process, then kill it if it ignores termination."""
    if process is None or process.returncode is not None:
        return
    try:
        process.terminate()
    except ProcessLookupError:
        pass
    try:
        await asyncio.wait_for(process.wait(), timeout=grace_seconds)
    except asyncio.TimeoutError:
        try:
            process.kill()
        except ProcessLookupError:
            pass
        await process.wait()


async def run_ffmpeg_process(
    process,
    user_id,
    *,
    timeout_seconds=3600,
    progress_callback=None,
    progress_interval=3.0,
    capture_stderr=False,
    poll_interval=0.5,
):
    """Monitor an already-started FFmpeg process.

    Progress is read from stdout when FFmpeg uses -progress pipe:1.
    The callback receives (out_time_us, monotonic_now).
    capture_stderr drains stderr for commands needing diagnostic output.
    Raises OperationCancelled or TimeoutError after stopping/reaping FFmpeg.
    Returns (return_code, stderr_bytes).
    """
    started = time.monotonic()
    last_progress = 0.0
    stderr = b""

    async def check_alive():
        if is_cancelled(user_id):
            raise OperationCancelled()
        if timeout_seconds and time.monotonic() - started >= timeout_seconds:
            raise TimeoutError(
                f"FFmpeg exceeded its {int(timeout_seconds)} second time limit."
            )

    try:
        if capture_stderr:
            communicate_task = asyncio.create_task(process.communicate())
            while not communicate_task.done():
                await check_alive()
                await asyncio.wait({communicate_task}, timeout=poll_interval)
            _, stderr = communicate_task.result()
        elif process.stdout is not None:
            while True:
                await check_alive()
                try:
                    line = await asyncio.wait_for(
                        process.stdout.readline(), timeout=poll_interval
                    )
                except asyncio.TimeoutError:
                    if process.returncode is not None:
                        break
                    continue
                if not line:
                    break
                if line.startswith(b"out_time_ms=") and progress_callback:
                    now = time.monotonic()
                    if now - last_progress >= progress_interval:
                        last_progress = now
                        try:
                            out_time_us = int(
                                line.decode(errors="ignore").split("=", 1)[1].strip() or 0
                            )
                        except (ValueError, IndexError):
                            out_time_us = 0
                        await progress_callback(out_time_us, now)
        else:
            while process.returncode is None:
                await check_alive()
                try:
                    await asyncio.wait_for(process.wait(), timeout=poll_interval)
                except asyncio.TimeoutError:
                    pass

        await check_alive()
        if timeout_seconds:
            remaining = max(0.01, timeout_seconds - (time.monotonic() - started))
            try:
                return_code = await asyncio.wait_for(process.wait(), timeout=remaining)
            except asyncio.TimeoutError:
                raise TimeoutError(
                    f"FFmpeg exceeded its {int(timeout_seconds)} second time limit."
                )
        else:
            return_code = await process.wait()
        return return_code, stderr
    except BaseException:
        await stop_process(process)
        raise
