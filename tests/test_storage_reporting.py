import tempfile
import unittest
from pathlib import Path

from utils.storage import directory_usage_with_subtree


class StorageUsageTests(unittest.TestCase):
    def test_app_and_temp_usage_share_one_result(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            temp = root / "temp"
            nested = temp / "job-1"
            nested.mkdir(parents=True)
            (root / "bot.py").write_bytes(b"12345")
            (nested / "output.bin").write_bytes(b"1234567")
            (temp / "partial.tmp").write_bytes(b"abc")

            app_usage, temp_usage = directory_usage_with_subtree(root, temp)

            self.assertEqual(app_usage, (15, 3))
            self.assertEqual(temp_usage, (10, 2))

    def test_missing_temp_directory_reports_zero_temp_usage(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "bot.py").write_bytes(b"123")

            app_usage, temp_usage = directory_usage_with_subtree(
                root, root / "temp"
            )

            self.assertEqual(app_usage, (3, 1))
            self.assertEqual(temp_usage, (0, 0))


if __name__ == "__main__":
    unittest.main()
