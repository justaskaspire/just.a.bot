import importlib.util
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "utils" / "message_cleanup.py"
SPEC = importlib.util.spec_from_file_location("message_cleanup_under_test", MODULE_PATH)
cleanup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cleanup)


class MessageCleanupStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_path = cleanup._DB_PATH
        cleanup._DB_PATH = Path(self.temp_dir.name) / "cleanup.sqlite3"
        cleanup._initialize_database()

    def tearDown(self):
        cleanup._DB_PATH = self.old_path
        self.temp_dir.cleanup()

    def test_schedule_is_persisted_and_due_records_are_read(self):
        cleanup._upsert_record(-100123, 77, 1000)
        self.assertEqual(
            cleanup._get_due_records(1000),
            [(-100123, 77, 0)],
        )

    def test_schedule_update_replaces_deadline_and_resets_retries(self):
        cleanup._upsert_record(123, 9, 100)
        cleanup._retry_record(123, 9, 0, 60)
        cleanup._upsert_record(123, 9, 200)
        with cleanup._connect() as connection:
            row = connection.execute(
                "SELECT delete_at, retry_at, attempts FROM scheduled_deletions "
                "WHERE chat_id = 123 AND message_id = 9"
            ).fetchone()
        self.assertEqual(row, (200.0, 200.0, 0))

    def test_completed_record_is_removed(self):
        cleanup._upsert_record(123, 10, 100)
        cleanup._remove_record(123, 10)
        self.assertEqual(cleanup._get_due_records(1000), [])


if __name__ == "__main__":
    unittest.main()
