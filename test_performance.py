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
