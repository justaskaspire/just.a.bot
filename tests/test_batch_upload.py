"""Batch delivery tests for .cp N, using a fake Telegram client."""
import ast
import asyncio
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "plugins" / "compressor.py"


class FakeInputMediaVideo:
    def __init__(self, media, **options):
        self.media = media
        self.options = options


def load_sender():
    """Load only the sender, so the tests need no Telegram packages or session."""
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    node = next(n for n in tree.body if getattr(n, "name", "") == "_send_batch_group")
    namespace = {"InputMediaVideo": FakeInputMediaVideo}
    exec(compile(ast.Module([node], []), str(SOURCE), "exec"), namespace)
    return namespace["_send_batch_group"]


class FakeClient:
    def __init__(self):
        self.calls = []

    async def send_video(self, chat_id, video, **options):
        self.calls.append(("video", [video], [options]))
        return object()

    async def send_media_group(self, chat_id, media):
        if not 2 <= len(media) <= 10:
            raise ValueError("album must have 2-10 items")
        self.calls.append(("album", [m.media for m in media], [m.options for m in media]))
        return [object() for _ in media]


def items(count):
    return [
        {"path": Path(f"batch/{i:03d}/clip{i}.mp4"), "thumb": Path(f"batch/{i:03d}/thumbnail.jpg"),
         "name": f"clip{i}.mp4", "caption": f"caption {i}", "duration": 3.6,
         "output_info": {"width": 854, "height": None}}
        for i in range(count)
    ]


class BatchUploadTests(unittest.TestCase):
    def test_group_sizes(self):
        send = load_sender()
        expected = {
            1: [("video", 1)], 2: [("album", 2)], 4: [("album", 4)], 10: [("album", 10)],
            11: [("album", 10), ("video", 1)], 20: [("album", 10), ("album", 10)],
        }
        for total, calls in expected.items():
            with self.subTest(total=total):
                client, batch = FakeClient(), items(total)
                for start in range(0, total, 10):
                    chunk = batch[start:start + 10]
                    sent = asyncio.run(send(client, 1, chunk))
                    self.assertEqual(len(sent), len(chunk))
                self.assertEqual([(kind, len(paths)) for kind, paths, _ in client.calls], calls)
                paths = [path for _, group, _ in client.calls for path in group]
                self.assertEqual(paths, [str(item["path"]) for item in batch])

    def test_metadata_is_preserved(self):
        send = load_sender()
        for count in (1, 2):
            client = FakeClient()
            asyncio.run(send(client, 1, items(count)))
            options = client.calls[0][2][0]
            self.assertEqual(options["caption"], "caption 0")
            self.assertEqual(options["thumb"], str(Path("batch/000/thumbnail.jpg")))
            self.assertEqual((options["duration"], options["width"], options["height"]), (4, 854, 0))
            self.assertTrue(options["supports_streaming"])


if __name__ == "__main__":
    unittest.main()
