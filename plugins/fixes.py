"""Show progress for every P0-P3 item in the Claude forensic audit."""

from pyrogram import filters
from pyrogram.types import Message

from bot import app
from config import Config

P = Config.CMD_PREFIX

# Statuses are based on merged PRs #31-#33, not on a live Telegram test.
ROADMAP = (
    ("P0", "0", "B1 — Instagram cookie exposure", "FIXED", "PR #31"),
    ("P1", "1", "Remove artificial sleeps from media job workers", "FIXED", "PR #32"),
    ("P1", "2", "B7 — Report failed media jobs as failed", "FIXED", "PR #32"),
    ("P1", "3", "B6 — Handle blank optional environment values", "FIXED", "PR #32"),
    ("P1", "4", "B2 — Exclude local secrets from Docker build context", "FIXED", "PR #32"),
    ("P1", "5", "B8 — Enforce consistent container resource/storage limits", "FIXED", "PR #32"),
    ("P1", "6", "B9 — Check AI attachment size before downloading", "FIXED", "PR #32"),
    ("P1", "7", "Throttle frequent progress/status edits", "FIXED", "PR #32"),
    ("P1", "8", "Avoid needless re-upload with Telegram-side copy when eligible", "FIXED", "PR #32"),
    ("P1", "9", "Limit FFmpeg threads to reduce resource pressure", "FIXED", "PR #32"),
    ("P2", "10", "Detect MP4 layout and avoid duplicate stream-compression downloads", "FIXED", "PR #33"),
    ("P2", "11", "Improve .ren batching, private-chat lookup, empty-message handling and cancellation", "FIXED", "PR #33"),
    ("P2", "12", "Fix .ai reply context, pinned provider selection and output parsing", "FIXED", "PR #33"),
    ("P2", "13", "Use a shared FFmpeg runner with progress, cancellation, timeout and cleanup", "FIXED", "PR #33"),
    ("P2", "14", "Fix Unicode search and move SQLite work off the event loop", "FIXED", "PR #33"),
    ("P2", "15", "Improve yt-dlp runtime support and format selection", "FIXED", "PR #33"),
    ("P2", "16", "Preserve aspect ratio and avoid upscaling small/portrait videos", "FIXED", "PR #33"),
    ("P2", "17", "Consolidate duplicate/unused code and shared utilities", "PARTIAL", "FFmpeg runner and selected cleanup merged; media/resource helpers and shared .ren/.renfull body remain to review"),
    ("P3", "18", "B3-B5 — Protected-content policy, Gemini key transport and auto-copy loop guard", "PENDING", "Needs code review and targeted tests"),
    ("P3", "19", "Update outdated help text, batch limits, language messages and AI reference", "PENDING", "Not included in merged PRs #31-#33"),
    ("P3", "20", "Lazy-load yt-dlp and langdetect to reduce idle memory", "PENDING", "Not included in merged PRs #31-#33"),
    ("P3", "21", "Add behavior tests with a fake client and integrate them into CI", "PENDING", "Static/compile CI passed; targeted behavior tests remain"),
)

EXTRA_REVIEW = (
    ("B16", "gallery-dl cancellation behavior — audit marked it confirmed; verify current implementation."),
)


@app.on_message(filters.me & filters.command("fixes", prefixes=P))
async def cmd_fixes(_, msg: Message):
    counts = {
        status: sum(1 for item in ROADMAP if item[3] == status)
        for status in ("FIXED", "PARTIAL", "PENDING")
    }
    lines = [
        "🧾 **CLAUDE AUDIT — P0 TO P3**",
        (
            f"✅ Fixed: {counts['FIXED']}  "
            f"🟡 Partial: {counts['PARTIAL']}  "
            f"🔴 Pending: {counts['PENDING']}"
        ),
        f"📋 Total roadmap items: {len(ROADMAP)}",
        "",
    ]

    for priority in ("P0", "P1", "P2", "P3"):
        group = [item for item in ROADMAP if item[0] == priority]
        lines.append(f"**{priority} ({len(group)} items)**")
        for _, number, title, status, evidence in group:
            icon = {"FIXED": "✅", "PARTIAL": "🟡", "PENDING": "🔴"}[status]
            lines.append(f"{icon} `{number}.` {title}")
            lines.append(f"   _{evidence}_")
        lines.append("")

    lines.extend([
        "**Additional audit follow-up**",
        "🟡 B16 — " + EXTRA_REVIEW[0][1],
        "",
        "Fixed = included in merged PRs #31-#33; this does not prove live-host behavior.",
        "Partial/pending items are not claimed as fixed. Re-test after deployment.",
    ])
    await msg.edit("\n".join(lines))
