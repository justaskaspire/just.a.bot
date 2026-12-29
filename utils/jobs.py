"""Single-worker FIFO jobs manager for resource-heavy media commands."""
import asyncio
import itertools
from collections import deque
from functools import wraps
from pyrogram import filters
from pyrogram.types import Message
from bot import app
from config import Config
from utils.message_cleanup import edit_and_schedule, schedule_message_delete
from utils.cancel_state import request_cancel, clear, is_cancelled, OperationCancelled

P = Config.CMD_PREFIX
_MAX_WAITING_JOBS = 10
_ids = itertools.count(1)
_waiting_jobs = deque()
_history = deque(maxlen=20)
_worker_task = None
_worker_lock = asyncio.Lock()
_paused = False
_resume_event = asyncio.Event()
_resume_event.set()
_active = None


async def _worker():
    global _active, _worker_task
    while True:
        await _resume_event.wait()
        if not _waiting_jobs:
            return
        job = _waiting_jobs.popleft()
        _active = job
        job["status"] = "running"
        _history.appendleft(job)
        try:
            await job["handler"](job["client"], job["message"])
            if is_cancelled(job["client"].me.id):
                job["status"] = "cancelled"
            if job.get("cancel_requested"):
                job["status"] = "cancelled"
            elif job["status"] == "running":
                job["status"] = "finished"
        except Exception as exc:
            job["status"] = "failed"
            job["error"] = str(exc)[:160]
            print(f"[JOBS] job {job['id']} failed: {exc}", flush=True)
        finally:
            clear(job["client"].me.id)
            _active = None


async def _ensure_worker():
    global _worker_task
    async with _worker_lock:
        if _worker_task is None or _worker_task.done():
            _worker_task = asyncio.create_task(_worker(), name="media-job-worker")


def jobs_job(label):
    def decorate(handler):
        @wraps(handler)
        async def wrapped(client, msg: Message):
            if len(_waiting_jobs) >= _MAX_WAITING_JOBS:
                schedule_message_delete(await msg.reply_text(f"Jobs list is full ({_MAX_WAITING_JOBS} waiting jobs). Try again later."), delay=60)
                return
            job = {"id": next(_ids), "label": label, "handler": handler,
                   "client": client, "message": msg, "status": "waiting"}
            _waiting_jobs.append(job)
            position = len(_waiting_jobs) + (1 if _active else 0)
            notice = await msg.reply_text(
                f"🕒 Added to jobs list\nJob: #{job['id']} — {label}\n"
                f"Position: {position}\nOnly one heavy job runs at a time. "
                f"Use {P}jobs to check."
            )
            await _ensure_worker()

            async def remove_notice():
                await asyncio.sleep(5)
                try:
                    await notice.delete()
                except Exception:
                    pass

            asyncio.create_task(remove_notice())
        return wrapped
    return decorate


def cancel_active_and_pause():
    """Request cancellation of only the active job and hold all waiting jobs."""
    global _paused
    if _active is None:
        return False
    _paused = True
    _resume_event.clear()
    _active["cancel_requested"] = True
    request_cancel(_active["client"].me.id, create=True)
    return True


@app.on_message(filters.me & filters.command("cancel", prefixes=P))
async def cancel_running_job(_, msg: Message):
    if cancel_active_and_pause():
        await edit_and_schedule(msg,"🛑 Cancellation requested for the running job. Waiting jobs are paused.")
    else:
        await edit_and_schedule(msg,"There is no running job to cancel.")


def _format_jobs():
    rows = [f"⚙️ Running: #{_active['id']} — {_active['label']}" if _active
            else "⚙️ Running: none"]
    if _paused:
        rows.append("⏸ Jobs paused")
    rows.append("Waiting:")
    rows.extend(f"⏸ #{j['id']} — {j['label']}" if _paused else f"🕒 #{j['id']} — {j['label']}" for j in _waiting_jobs) if _waiting_jobs else rows.append("none")
    recent = [j for j in _history if j is not _active]
    if recent:
        rows.append("Recent:")
        rows.extend(f"{'✅' if j['status'] == 'finished' else '❌' if j['status'] == 'failed' else '🛑' if j['status'] == 'cancelled' else '⏳'} "
                    f"#{j['id']} — {j['label']} ({j['status']})" for j in recent[:5])
    return "\n".join(rows)


@app.on_message(filters.me & filters.command("jobs", prefixes=P))
async def jobs_status(_, msg: Message):
    await edit_and_schedule(msg,"📋 Media jobs\n\n" + _format_jobs())


@app.on_message(filters.me & filters.command("pausejobs", prefixes=P))
async def pause_jobs(_, msg: Message):
    global _paused
    _paused = True
    _resume_event.clear()
    await edit_and_schedule(msg,"⏸ Jobs paused. The current job will finish; waiting jobs will not start.")


@app.on_message(filters.me & filters.command("startjobs", prefixes=P))
async def resume_jobs(_, msg: Message):
    global _paused
    _paused = False
    _resume_event.set()
    await edit_and_schedule(msg,"▶️ Jobs resumed. Waiting jobs will continue in their original order.")
    await _ensure_worker()


@app.on_message(filters.me & filters.command("clearjobs", prefixes=P))
async def clear_jobs(_, msg: Message):
    count = len(_waiting_jobs)
    while _waiting_jobs:
        job = _waiting_jobs.popleft()
        job["status"] = "cancelled"
        _history.appendleft(job)
    await edit_and_schedule(msg,f"🧹 Removed {count} waiting job(s). The running job was not interrupted.")


@app.on_message(filters.me & filters.command("canceljob", prefixes=P))
async def cancel_waiting_job(_, msg: Message):
    parts = (msg.text or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[1].isdigit():
        await edit_and_schedule(msg,f"Usage: {P}canceljob <job_id>")
        return
    job_id = int(parts[1])
    for job in list(_waiting_jobs):
        if job["id"] == job_id:
            _waiting_jobs.remove(job)
            job["status"] = "cancelled"
            _history.appendleft(job)
            await edit_and_schedule(msg,f"🛑 Cancelled waiting job #{job_id}.")
            return
    await edit_and_schedule(msg,"That job is not waiting. Use .cancel to stop the active operation.")
