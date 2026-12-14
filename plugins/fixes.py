"""Show the progress of fixes from the Claude forensic audit."""

from pyrogram import filters
from pyrogram.types import Message

from bot import app
from config import Config

P = Config.CMD_PREFIX

COMPLETED = (
    ("P0", "B1", "Instagram cookie exposure in downloader", "PR #31"),
    ("P1", "B2", "Docker build excludes local secrets", "PR #32"),
    ("P1", "B6", "Blank optional environment values no longer crash startup", "PR #32"),
    ("P1", "B7", "Media job failures are reported as failures", "PR #32"),
    ("P1", "R1", "Removed artificial waits from the media job worker", "PR #32"),
    ("P1", "B8", "Centralized resource limits and storage checks", "PR #32"),
    ("P1", "B9", "AI attachment size is checked before download", "PR #32"),
    ("P1", "R2", "Telegram-side copy used where eligible", "PR #32"),
    ("P1", "R3", "Progress updates throttled; FFmpeg threads limited", "PR #32"),
    ("P2", "B10-B11", "Forwarding lookup, batching, skip rules and cancellation", "PR #33"),
    ("P2", "B12-B14", "AI reply context, pinned provider and plain-text output", "PR #33"),
    ("P2", "B15/B20", "Unicode-aware search and SQLite work off the event loop", "PR #33"),
    ("P2", "B17-B19/B21", "Shared FFmpeg runner, cancellation, timeout and cleanup", "PR #33"),
    ("P2", "B22-B23", "yt-dlp runtime support and portrait format selection", "PR #33"),
    ("P2", "R4/R16", "Stream fallback reuse and aspect-ratio-preserving compression", "PR #33"),
    ("P2", "Cleanup", "Removed confirmed unused helpers, imports and dependency", "PR #33"),
)

REVIEW = (
    ("B3", "Protected Telegram content handling — verify policy and behavior."),
    ("B4", "Gemini API key in request URL — potential exposure; investigate."),
    ("B5", "Auto-copy source/destination loop — potential infinite loop; investigate."),
    ("B16", "gallery-dl cancellation — audit marked this as confirmed; verify current behavior."),
)

@app.on_message(filters.me & filters.command("fixes", prefixes=P))
async def cmd_fixes(_, msg: Message):
    lines = [
        "🧾 **CLAUDE AUDIT — FIX TRACKER**",
        "",
        f"✅ **Completed / merged: {len(COMPLETED)}**",
    ]
    for priority, issue, description, pr in COMPLETED:
        lines.append(f"• \x60{priority} {issue}\x60 — {description} ({pr})")

    lines.extend(["", f"🟡 **Still to review: {len(REVIEW)}**"])
    for issue, description in REVIEW:
        lines.append(f"• \x60{issue}\x60 — {description}")

    lines.extend([
        "",
        "Completed means included in merged PRs #31–#33; CI passed for those changes.",
        "Review items are not claimed as fixed. Re-test on the live bot after deployment.",
    ])
    await msg.edit("\\n".join(lines))
