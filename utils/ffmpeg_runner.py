"""Shared FFmpeg child-process cleanup helpers."""
import asyncio


async def stop_process(process, grace_seconds=3):
    """Terminate an FFmpeg process and force-kill it if it does not exit."""
    if process is None or process.returncode is not None:
        return
    try:
        process.terminate()
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(process.wait(), timeout=grace_seconds)
    except asyncio.TimeoutError:
        try:
            process.kill()
        except ProcessLookupError:
            pass
        await process.wait()
