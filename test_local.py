import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import bot, engine, isolated, transport
from test_bot import document, noop


class LocalMode(unittest.TestCase):
    def test_outside_root(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(transport, "ROOT", Path(tmp)),
        ):
            (Path(tmp) / "bad").symlink_to(Path(__file__).resolve())
            with self.assertRaises(engine.InputError):
                transport.local_path(Path(tmp) / "bad", None, 100000)

    @patch.dict(os.environ, BOT_TOKEN="test", PDFSCAN_WORKERS="2", PDFSCAN_LOCAL="1")
    def test_direct_and_parallel(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(transport, "LOCAL", True),
            patch.object(transport, "ROOT", Path(tmp)),
            patch.object(transport, "STATE", Path(tmp)),
        ):
            path = Path(tmp) / "book.pdf"
            path.write_bytes(document(30))
            with path.open("ab") as out:
                out.truncate(66 * 1024**2)
            doc = {
                "file_name": "direct.pdf",
                "file_id": "local",
                "file_size": path.stat().st_size,
            }

            def respond(method, **kw):
                return (
                    {"file_path": str(path)}
                    if method == "getFile"
                    else {"message_id": 1}
                )

            with (
                patch.object(bot, "api", side_effect=respond) as api,
                patch.object(bot, "fetch", side_effect=AssertionError),
                patch.object(bot, "OWNER", "42"),
                patch.object(bot, "state", bot.DEFAULT.copy()),
            ):
                bot.handle({"chat": {"type": "private", "id": 42}, "document": doc})
                item, opt = bot.pending.get_nowait()
                bot.pending.task_done()
                bot.convert_job(item, opt, {})
            files = [
                c.kwargs["files"]["document"]
                for c in api.call_args_list
                if c.args[0] == "sendDocument"
            ]
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0][0], "direct.md")
            self.assertIn(b"Chapter 30", files[0][1])
            self.assertFalse(list(Path(tmp).glob("*.snap")))
            self.assertTrue(path.exists())

    @patch.dict(os.environ, BOT_TOKEN="test")
    def test_durable(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(transport, "STATE", Path(tmp)),
        ):
            path = Path(tmp) / "a.pdf"
            path.write_bytes(document(12))

            def a(*args):
                pass

            def b(*args):
                pass

            transport.attach_checkpoint(path, bot.DEFAULT, a, noop)
            a.backup(b'{"items":"secret"}')
            transport.attach_checkpoint(path, bot.DEFAULT, b, noop)
            self.assertEqual(b.resume, b'{"items":"secret"}')
            self.assertNotIn(b"secret", next(Path(tmp).glob("*.snap")).read_bytes())

    def test_parallel_equivalence(self):
        data = document(35)
        outputs = []
        for workers in ("1", "2"):
            with patch.dict(os.environ, PDFSCAN_WORKERS=workers):
                stats = []

                def tick(n, total, info):
                    stats.append(info.get("step"))

                outputs.append(
                    isolated.convert(None, data, bot.DEFAULT, tick, noop, noop)
                )
                if workers == "2":
                    self.assertIn("Два процесса", stats)
        self.assertEqual(outputs[0], outputs[1])

    def test_bilingual(self):
        with engine.pdf.open() as pdf:
            for i in range(10):
                p = pdf.new_page()
                p.insert_htmlbox(
                    (30, 50, 510, 350),
                    '<div>Ўзбекистон ҳақида китоб</div><div dir="rtl">إِنَّهُمْ فِتْيَةٌ ۝ ١٣</div><div>Chapter '
                    + str(i + 1)
                    + "</div>",
                )
            data = pdf.tobytes()
        outputs = []
        for workers in ("1", "2"):
            with patch.dict(os.environ, PDFSCAN_WORKERS=workers):
                outputs.append(
                    isolated.convert(None, data, bot.DEFAULT, noop, noop, noop)
                )
        self.assertEqual(outputs[0], outputs[1])
        self.assertIn("١٣", engine.assemble(outputs[1][0]))

    def test_cloud_large_button(self):
        with (
            patch.object(bot, "OWNER", "42"),
            patch.object(bot, "state", bot.DEFAULT.copy()),
            patch.dict(os.environ, RENDER_EXTERNAL_URL="https://test.invalid"),
            patch.object(bot, "api") as api,
        ):
            bot.handle(
                {
                    "chat": {"type": "private", "id": 42},
                    "document": {"file_name": "sample.pdf", "file_size": 70000000},
                }
            )
            self.assertIn("upload#", api.call_args.kwargs["reply_markup"])
            bot.uploads.slot.cancel()
