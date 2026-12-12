import os, json, hashlib, queue, unittest
from unittest.mock import patch
from cryptography.exceptions import InvalidTag
import bot, engine, uploads, vision, isolated
from test_bot import document, noop


class VersionThree(unittest.TestCase):
    def test_out_of_order(self):
        slot = uploads.Slot()
        self.addCleanup(slot.cancel)
        q = queue.Queue()
        key = slot.issue(bot.DEFAULT)
        parts = [b"%PDF-123", b"456789ab", b"cdef"]
        hashes = [hashlib.sha256(p).hexdigest() for p in parts]
        uid = hashlib.sha256("".join(hashes).encode()).hexdigest()

        def put(i, digest=None):
            return slot.accept(
                key, uid, "a.pdf", 20, i * 8, parts[i], q, digest or hashes[i]
            )[0]

        with patch.object(uploads, "CHUNK", 8):
            self.assertEqual(put(0), 202)
            self.assertEqual(put(2, "bad"), 422)
            self.assertEqual(put(2), 202)
            self.assertEqual(put(2), 202)
            self.assertEqual(sorted(slot.received), [0, 16])
            self.assertTrue(q.empty())
            self.assertEqual(put(1), 200)
            self.assertEqual(put(1), 200)
            book, _ = q.get()
            self.addCleanup(slot.release, book)
            self.assertEqual(book.path.read_bytes(), b"".join(parts))
            self.assertTrue(q.empty())

    @patch.dict(os.environ, BOT_TOKEN="local-test-only")
    def test_authenticated_checkpoint(self):
        blob = uploads.seal(b"sample", "abc", bot.DEFAULT)
        self.assertEqual(uploads.unseal(blob, "abc", bot.DEFAULT), b"sample")
        with self.assertRaises(InvalidTag):
            uploads.unseal(blob, "other", bot.DEFAULT)
        with self.assertRaises(InvalidTag):
            uploads.unseal(blob, "abc", dict(bot.DEFAULT, lang="ara"))
        with self.assertRaises(InvalidTag):
            uploads.unseal(blob[:-1] + bytes([blob[-1] ^ 1]), "abc", bot.DEFAULT)

    def test_resume(self):
        data = document(21)
        with engine.pdf.open(stream=data, filetype="pdf") as doc:
            snapshots = []
            result = engine.process(
                doc,
                list(range(21)),
                bot.DEFAULT,
                noop,
                save=lambda state: snapshots.append(json.dumps(state).encode()),
            )
        self.assertEqual([len(json.loads(s)["parts"]) for s in snapshots], [10, 20, 21])
        observed = []

        def progress(n, total, metrics):
            observed.append(n)

        progress.resume = snapshots[0]
        restored = isolated.convert(None, data, bot.DEFAULT, progress, noop, noop)
        self.assertEqual(json.loads(json.dumps(result)), restored)
        self.assertGreaterEqual(min(observed), 10)

    def test_cache(self):
        cache = engine.FragmentCache()
        with (
            engine.pdf.open(stream=document(2), filetype="pdf") as doc,
            patch.object(engine, "recognize", return_value="إِنَّهُمْ ۝ ١٣") as mock,
        ):
            for i in [0, 1]:
                self.assertEqual(
                    cache(doc[i], engine.pdf.Rect(10, 10, 500, 40), "ara", "6"),
                    "إِنَّهُمْ ۝ ١٣",
                )
            self.assertEqual(mock.call_count, 1)
            cache(doc[1], engine.pdf.Rect(10, 10, 500, 40), "ara", "11")
            self.assertEqual(mock.call_count, 2)
            with patch.object(vision, "read_page", return_value=("abcd", 85)) as read:
                for lang in ["ara", "ara", "rus"]:
                    vision.ocr(doc[0], lang, cache=cache)
                self.assertEqual(read.call_count, 2)
