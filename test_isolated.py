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
        self.assertEqual(calls, ["read", "repair", "read"])
        files = [c.kwargs for c in api.call_args_list if c.args[0] == "sendDocument"]
        self.assertEqual(len(files), 1)
        self.assertIn("пересобранная", files[0]["caption"])
        self.assertTrue(files[0]["files"]["document"][0].endswith(".md"))

    def test_failure_after_retry(self):
        with (
            patch.object(isolated, "monitor", side_effect=[-11, 0, -11]),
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
