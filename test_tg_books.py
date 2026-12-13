import asyncio, os, unittest, tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock
from telethon import TelegramClient, types
from telethon.sessions import MemorySession
import bot, cloud, tg_books
from test_bot import document
from test_cloud import Bucket


class Direct(unittest.TestCase):
    def setUp(self):
        self.store = cloud.Store(Bucket())
        self.jobs = []
        self.g = cloud.Gateway(self.store, self.jobs.append)
        self.message = dict(
            chat=dict(type="private", id=42),
            message_id=75,
            document=dict(file_name="Book.pdf", file_size=66 * 1024**2, file_id="x"),
        )
        for ctx in (
            patch.dict(os.environ, BOT_TOKEN="fake", PDFSCAN_TG="123:" + "f" * 32),
            patch.object(bot, "api", return_value={"message_id": 12}),
            patch.object(bot, "TOKEN", "fake"),
            patch.object(bot, "OWNER", "42"),
            patch.object(bot, "gateway", self.g),
            patch.object(bot, "last", None),
            patch.object(bot, "state", bot.DEFAULT.copy()),
            patch.object(bot, "counts", dict(done=0, failed=0, pages=0)),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_limit(self):
        self.message["document"]["file_size"] = tg_books.LIMIT + 1
        self.g.message(1, self.message)
        self.assertFalse(self.jobs)

    def test_unconfigured(self):
        self.g.message(2, self.message)
        with patch.dict(os.environ, PDFSCAN_TG=""):
            cloud.worker(self.store, self.jobs[0])
        self.assertIn("/large", self.g.status(self.jobs[0])["status"])

    def test_download(self):
        raw = document(3)
        size = self.message["document"]["file_size"]
        data = raw[:-10] + b" " * (size - len(raw)) + raw[-10:]
        self.g.message(3, self.message)
        self.g.message(3, self.message)
        self.assertEqual(len(self.jobs), 1)
        with patch(
            "telethon.TelegramClient", side_effect=lambda *a, **kw: self.client(data)
        ):
            cloud.worker(self.store, self.jobs[0])
        files = [
            c.kwargs["files"]["document"]
            for c in bot.api.call_args_list
            if c.args[0] == "sendDocument"
        ]
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0][0], "Book.md")
        self.assertIn(b"Chapter 3", files[0][1])
        self.assertEqual(self.g.status(self.jobs[0])["end"], "ok")

    def client(self, data):
        c = TelegramClient(MemorySession(), 123, "f" * 32, receive_updates=False)
        doc = types.Document(
            id=123,
            access_hash=1,
            file_reference=b"x",
            date=None,
            mime_type="application/pdf",
            size=len(data),
            dc_id=2,
            attributes=[],
        )
        c.session.set_dc(2, "127.0.0.1", 443)
        c.start = AsyncMock()
        c.disconnect = AsyncMock()
        c.get_messages = AsyncMock(
            return_value=SimpleNamespace(
                sender_id=42, is_private=True, out=False, id=75, document=doc
            )
        )

        async def mock_call(sender, request):
            await asyncio.sleep(0)
            return SimpleNamespace(
                bytes=data[request.offset : request.offset + request.limit]
            )

        c._call = mock_call
        return c

    def test_multiblock(self):
        async def run(path):
            data = b"%PDF-" + os.urandom(tg_books.BLOCK * 5)
            doc = dict(self.message["document"], message_id=75, file_size=len(data))
            for owner in ("123", "42"):
                client = self.client(data)
                job = tg_books.transfer(client, doc, owner, path, lambda *_: None)
                if owner != "42":
                    with self.assertRaises(ValueError):
                        await job
                else:
                    self.assertEqual(await job, cloud.sha(data))
                    self.assertEqual(path.read_bytes(), data)
            with self.assertRaises(ValueError):
                await tg_books.transfer(
                    self.client(b"x" * len(data)), doc, "42", path, lambda *_: None
                )

        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(run(Path(tmp) / "test.pdf"))
