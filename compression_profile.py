"""Shared defaults and FFmpeg argument helpers for video compression."""
from functools import lru_cache
import re
import subprocess


# Landscape: 854x480. Portrait: 480x854. Square: 480x480.
# Clamp input dimensions first to avoid upscaling, preserve aspect ratio,
# and force even dimensions for broad encoder/container compatibility.
VIDEO_FILTER = (
    "scale=w='if(gte(iw,ih),min(854,iw),min(480,iw))':"
    "h='if(gte(iw,ih),min(480,ih),min(854,ih))':"
    "force_original_aspect_ratio=decrease:force_divisible_by=2"
)


def build_video_filter():
    """Return the aspect-ratio-safe, no-upscale 480p scale filter."""
    return VIDEO_FILTER


@lru_cache(maxsize=4)
def get_video_encoder_settings(ffmpeg_path):
    """Prefer H.265; fall back to H.264 only when libx265 is unavailable."""
    try:
        result = subprocess.run(
            [ffmpeg_path, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Could not inspect FFmpeg encoders: {exc}") from exc

    available = result.stdout + "\n" + result.stderr
    if result.returncode != 0:
        raise RuntimeError("FFmpeg could not list its available encoders.")
    if re.search(r"\blibx265\b", available):
        return "libx265", [
            "-c:v", "libx265", "-preset", "medium", "-crf", "27",
            "-pix_fmt", "yuv420p", "-tag:v", "hvc1",
        ]
    if re.search(r"\blibx264\b", available):
        return "libx264", [
            "-c:v", "libx264", "-preset", "medium", "-crf", "26",
            "-pix_fmt", "yuv420p",
        ]
    raise RuntimeError(
        "FFmpeg has neither libx265 nor libx264. Install an FFmpeg build "
        "with at least one of these encoders."
    )
