import os, json, queue, threading, unittest
from unittest.mock import patch
from http.server import ThreadingHTTPServer
import requests
import bot, uploads
from test_bot import document


class UploadTests(unittest.TestCase):
    def setUp(self):
        self.q = queue.Queue(1)
        self.slot = uploads.Slot()
        for obj, k, val in [
            (bot, "OWNER", "42"),
            (bot, "TOKEN", "fake"),
            (bot, "state", bot.DEFAULT.copy()),
            (bot, "pending", self.q),
            (uploads, "slot", self.slot),
        ]:
            m = patch.object(obj, k, val)
            m.start()
            self.addCleanup(m.stop)
        self.addCleanup(self.slot.cancel)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), bot.make_handler())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}/upload"
        with (
            patch.dict(os.environ, RENDER_EXTERNAL_URL="https://test.invalid"),
            patch.object(bot, "api") as api,
        ):
            bot.dispatch({"chat": {"type": "private", "id": 43}, "text": "/large"})
            self.assertIsNone(self.slot.token)
            bot.dispatch({"chat": {"type": "private", "id": 42}, "text": "/large"})
            link = json.loads(api.call_args.kwargs["reply_markup"])["inline_keyboard"][
                0
            ][0]["url"]
        self.headers = {
            "X-Key": link.split("#")[1],
            "X-Upload": "a" * 32,
            "X-Name": "test.pdf",
        }

    def post(self, data, total, offset=0, **override):
        h = dict(
            self.headers, **{"X-Size": str(total), "X-Offset": str(offset)}, **override
        )
        return requests.post(self.url, data=data, headers=h, timeout=10).status_code

    def test_limits(self):
        self.assertIn("Выбрать PDF", requests.get(self.url, timeout=5).text)
        self.assertEqual(self.post(b"%PDF-", 100, **{"X-Key": "b" * 43}), 403)
        self.assertEqual(self.post(b"%PDF-", uploads.LIMIT + 1), 413)
        self.assertEqual(self.post(b"bad", 3), 400)
        self.assertEqual(self.post(b"%PDF-", 10), 202)
        path = self.slot.book.path
        self.assertEqual(self.post(b"%PDF-", 10), 202)
        self.assertEqual(self.post(b"!", 10, 8), 409)
        self.slot.expire(self.slot.token)
        self.assertFalse(path.exists())
        self.assertEqual(self.post(b"%PDF-", 10), 403)

    def test_clear(self):
        data = document(2)
        self.assertEqual(self.post(data, len(data)), 200)
        path = self.slot.busy.path
        with patch.object(bot, "api"):
            bot.dispatch({"chat": {"type": "private", "id": 42}, "text": "/clear"})
        self.assertFalse(path.exists())
        self.assertTrue(self.q.empty())

    def run_book(self, data):
        for pos in range(0, len(data), uploads.CHUNK):
            part = data[pos : pos + uploads.CHUNK]
            self.assertEqual(
                self.post(part, len(data), pos),
                200 if pos + len(part) == len(data) else 202,
            )
        self.assertEqual(self.post(part, len(data), pos), 200)
        self.assertEqual(self.q.qsize(), 1)
        item, opts = self.q.get()
        try:
            self.assertEqual(item.path.stat().st_size, len(data))
            with (
                patch.object(bot, "api", return_value={"message_id": 1}) as api,
                patch.object(bot, "fetch", side_effect=AssertionError),
            ):
                bot.convert_job(item, opts, {"status": ""})
            docs = [
                c.kwargs["files"]["document"]
                for c in api.call_args_list
                if c.args[0] == "sendDocument"
            ]
            self.assertEqual(len(docs), 1)
            self.assertEqual(docs[0][0], "test.md")
            return docs[0][1].decode("utf-8-sig")
        finally:
            self.slot.release(item)
            self.assertFalse(item.path.exists())

    def test_send(self):
        self.assertIn("Chapter 4", self.run_book(document(5)))
