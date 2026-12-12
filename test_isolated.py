import sys
import unittest
from unittest.mock import patch
import bot
import isolated
from test_bot import document


class Recovery(unittest.TestCase):
    def test_retry_after_crash(self):
        monitor = isolated.monitor
        calls = []

        def crash_once(args, *rest):
            if not calls:
                args = [sys.executable, "-c", "import os; os._exit(139)"]
            calls.append(rest[-1])
            return monitor(args, *rest)

        with (
            patch.object(isolated, "monitor", crash_once),
            patch.object(bot, "api", return_value={"message_id": 1}) as api,
            patch.object(bot, "fetch", return_value=document()),
        ):
            bot.convert_job({"file_name": "test.pdf"}, bot.DEFAULT, {})
        self.assertEqual(calls, ["read", "repair", "safe"])
        files = [c.kwargs for c in api.call_args_list if c.args[0] == "sendDocument"]
        self.assertEqual(len(files), 1)
        self.assertIn("пересобранная", files[0]["caption"])
        self.assertTrue(files[0]["files"]["document"][0].endswith(".md"))

    def test_failure_after_retry(self):
        with (
            patch.object(isolated, "monitor", side_effect=[-11, 0, -11, -11]),
            patch.object(bot, "api", return_value={"message_id": 1}) as api,
            patch.object(bot, "fetch", return_value=document()),
        ):
            bot.convert_job({"file_name": "test.pdf"}, bot.DEFAULT, {})
        self.assertIn("прервалась", api.call_args.kwargs["text"])
        self.assertFalse(any(c.args[0] == "sendDocument" for c in api.call_args_list))

    def test_cancel(self):
        with (
            patch.object(isolated, "monitor", side_effect=bot.Cancelled),
            patch.object(bot, "api", return_value={"message_id": 1}) as api,
            patch.object(bot, "fetch", return_value=document()),
        ):
            bot.convert_job({"file_name": "test.pdf"}, bot.DEFAULT, {})
        self.assertIn("Остановлено", api.call_args.kwargs["text"])

    def test_double_crash(self):
        monitor = isolated.monitor
        calls = []

        def fail_native(args, *rest):
            calls.append(rest[-1])
            if rest[-1] in ("read", "safe"):
                return -11
            return monitor(args, *rest)

        with (
            patch.object(isolated, "monitor", fail_native),
            patch.object(bot, "api", return_value={"message_id": 1}) as api,
            patch.object(bot, "fetch", return_value=document(116)),
        ):
            bot.convert_job({"file_name": "test.pdf"}, bot.DEFAULT, {})
        self.assertEqual(calls, ["read", "repair", "safe", "poppler"])
        files = [c.kwargs for c in api.call_args_list if c.args[0] == "sendDocument"]
        self.assertEqual(len(files), 1)
        self.assertIn("Poppler", files[0]["caption"])
        result = files[0]["files"]["document"][1].decode("utf-8-sig")
        self.assertIn("Chapter 116", result)
        self.assertEqual(result.count("Chapter "), 116)

    def test_reserve_scan(self):
        import io, tempfile, formats, reserve
        from pathlib import Path
        from PIL import Image, ImageDraw, ImageFont

        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 55)
        im = Image.new("L", (1000, 250), 255)
        ImageDraw.Draw(im).text((40, 60), "Ўзбекистон ҳақида китоб", font=font, fill=0)
        buf = io.BytesIO()
        im.save(buf, "PNG")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scan.pdf"
            path.write_bytes(formats.photo(buf.getvalue()))
            text, used, _ = reserve.read(
                path, 0, dict(bot.DEFAULT, lang="uzb_cyrl"), True
            )
            self.assertTrue(used)
            self.assertIn("Ўзбекистон", text)

    def test_no_preflight(self):
        import engine
        from test_bot import noop

        with (
            engine.pdf.open(stream=document(12), filetype="pdf") as doc,
            patch.object(engine.md, "IdentifyHeaders") as headers,
        ):
            result = engine.process(doc, list(range(12)), bot.DEFAULT, noop, safe=True)
            self.assertEqual(len(result[0]), 12)
            headers.assert_not_called()
