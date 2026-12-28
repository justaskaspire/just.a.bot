"""Unit tests for the shared video compression profile."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from compression_profile import VIDEO_FILTER, build_video_filter, get_video_encoder_settings


class CompressionProfileTests(unittest.TestCase):
    def test_filter_preserves_aspect_ratio_and_uses_orientation_caps(self):
        value = build_video_filter()
        self.assertEqual(value, VIDEO_FILTER)
        self.assertIn("min(854,iw)", value)
        self.assertIn("min(480,iw)", value)
        self.assertIn("min(480,ih)", value)
        self.assertIn("min(854,ih)", value)
        self.assertIn("force_original_aspect_ratio=decrease", value)
        self.assertIn("force_divisible_by=2", value)
        self.assertNotIn("pad=", value)
        self.assertNotIn("fps=", value)

    @patch("compression_profile.subprocess.run")
    def test_prefers_h265_medium_crf27(self, run):
        run.return_value = SimpleNamespace(
            stdout=" V....D libx265 H.265 / HEVC", stderr="", returncode=0
        )
        encoder, args = get_video_encoder_settings("/usr/bin/ffmpeg-h265-test")
        self.assertEqual(encoder, "libx265")
        self.assertIn("medium", args)
        self.assertIn("27", args)
        self.assertIn("hvc1", args)

    @patch("compression_profile.subprocess.run")
    def test_falls_back_to_h264_when_h265_is_missing(self, run):
        run.return_value = SimpleNamespace(
            stdout=" V....D libx264 H.264 / AVC", stderr="", returncode=0
        )
        encoder, args = get_video_encoder_settings("/usr/bin/ffmpeg-h264-test")
        self.assertEqual(encoder, "libx264")
        self.assertIn("medium", args)
        self.assertIn("26", args)
        self.assertNotIn("hvc1", args)


if __name__ == "__main__":
    unittest.main()
