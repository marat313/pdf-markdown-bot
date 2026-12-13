import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engine
import pipeline
import cloud
import uploads
from test_bot import document


class PerformanceTests(unittest.TestCase):
    def test_worker_count(self):
        for raw, expected in (("bad", 1), ("0", 1), ("2", 2), ("4", 4), ("8", 8), ("999", 8)):
            with patch.dict(os.environ, PDFSCAN_WORKERS=raw):
                self.assertEqual(pipeline.worker_count(), expected)

    def test_parallel_text_preserves_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "input.pdf"
            path.write_bytes(document(12))
            options = {"mode": "fast", "lang": "auto", "spec": ""}
            with engine.pdf.open(str(path)) as doc:
                idx = list(range(len(doc)))
                expected = engine.process(doc, idx, options, lambda *args: None)[0]
            for count in ("2", "4"):
                with patch.dict(os.environ, PDFSCAN_WORKERS=count):
                    metrics = {}
                    result = pipeline.process(path, idx, options, lambda *args: None,
                                              None, None, metrics)
                    self.assertEqual(result[0], expected)
                    self.assertEqual(metrics["workers"], int(count))
                    self.assertGreater(metrics["page_work_seconds"], 0)

    def test_chunk_order_and_integrity(self):
        data = b"abcdefghijklmnop"
        chunks = [data[i:i+5] for i in range(0, len(data), 5)]
        identity = cloud.sha("".join(map(cloud.sha, chunks)).encode())
        class Store:
            def get(self, name, binary=False):
                return chunks[int(name.rsplit("/", 1)[-1]) // 5]
        with tempfile.TemporaryDirectory() as tmp, patch.object(uploads, "CHUNK", 5):
            path = Path(tmp) / "input.pdf"
            cloud.download(Store(), "test/", {"total": len(data), "identity": identity}, path)
            self.assertEqual(path.read_bytes(), data)
            with self.assertRaises(ValueError):
                cloud.download(Store(), "test/", {"total": len(data), "identity": "bad"}, path)

    def test_unreadable_final_page_keeps_checkpoint_and_order(self):
        import reserve
        import bot
        import subprocess
        import study
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "input.pdf"
            path.write_bytes(document(12))
            options = dict(bot.DEFAULT, mode="fast")
            # Exercise the real failed-extraction branch of the last-resort reader.
            with patch.object(reserve, "call", side_effect=subprocess.TimeoutExpired("poppler", 90)):
                failed = reserve.read(path, 11, options, True)
            self.assertIn("Страница PDF 12: текст не извлечён", failed[0])
            self.assertFalse(failed[1])
            original = reserve.read
            def read_one(path, i, opt, illustrated):
                return failed if i == 11 else original(path, i, opt, illustrated)
            checkpoints = []
            import copy
            def save(state):
                checkpoints.append(copy.deepcopy(state))
            with patch.dict(os.environ, PDFSCAN_WORKERS="4"), patch.object(reserve, "read", read_one):
                result = reserve.process(path, options, lambda *args: None, None, save, {})
                resumed = reserve.process(path, options, lambda *args: None, checkpoints[0], None, {})
            self.assertEqual([i for i, _ in result[0]], list(range(12)))
            self.assertEqual(resumed[0], result[0])
            self.assertIn("Без извлечённого текста — 1 стр.: 12", result[1])
            self.assertIn(11, result[4])
            text = engine.assemble(result[0])
            self.assertIn("Chapter 1", text)
            self.assertIn("Chapter 11", text)
            self.assertIn(failed[0], text)
            self.assertIn(failed[0], study.prepare(text)[0])

    def test_all_unreadable_is_not_reported_as_success(self):
        options = {"mode": "fast", "lang": "auto", "spec": ""}
        with self.assertRaises(engine.InputError):
            engine.process(None, [0], options, lambda *args: None, safe=True,
                           alternate=lambda i: ("> ⚠ Страница PDF 1: текст не извлечён. Сверить с оригиналом.", False, ["ошибка"]))
