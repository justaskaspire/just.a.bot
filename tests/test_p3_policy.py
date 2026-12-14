import unittest

from utils.p3_policy import (
    gemini_api_headers,
    is_drm_protected,
    is_telegram_content_protected,
    should_auto_copy,
)


class P3PolicyTests(unittest.TestCase):
    def test_auto_copy_disabled_without_destination(self):
        self.assertFalse(should_auto_copy(-1001, 0, (-1001,), -1001))

    def test_auto_copy_rejects_destination_in_source_list(self):
        self.assertFalse(should_auto_copy(-1001, -1002, (-1001, -1002), -1001))

    def test_auto_copy_accepts_configured_source(self):
        self.assertTrue(should_auto_copy(-1001, -1002, (-1001,), -1001))

    def test_auto_copy_rejects_unconfigured_chat(self):
        self.assertFalse(should_auto_copy(-1003, -1002, (-1001,), -1003))

    def test_drm_policy_only_rejects_explicit_drm_metadata(self):
        self.assertTrue(is_drm_protected({"has_drm": True}))
        self.assertFalse(is_drm_protected({"has_drm": False}))
        self.assertFalse(is_drm_protected({}))
        self.assertFalse(is_drm_protected(None))

    def test_telegram_protected_content_is_never_downloaded(self):
        class Message:
            has_protected_content = True

        self.assertTrue(is_telegram_content_protected(Message()))
        self.assertFalse(is_telegram_content_protected(object()))

    def test_gemini_key_is_sent_in_header(self):
        headers = gemini_api_headers("test-secret")
        self.assertEqual(headers["x-goog-api-key"], "test-secret")
        self.assertNotIn("key", headers)


if __name__ == "__main__":
    unittest.main()
