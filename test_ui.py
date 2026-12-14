"""Menu integration tests: actual gateway, in-memory storage, mocked Telegram."""
import json
import os
import threading
import unittest
from unittest.mock import patch

import bot
import cloud
from test_cloud import Bucket


class MenuTests(unittest.TestCase):
    def setUp(self):
        self.store = cloud.Store(Bucket())
        self.jobs = []
        self.gateway = cloud.Gateway(self.store, self.jobs.append)
        self.key = 100
        for ctx in (
            patch.dict(os.environ, {"BOT_TOKEN":"fake", "RENDER_EXTERNAL_URL":"https://example.test", "PDFSCAN_AI_ENABLED":"0"}),
            patch.object(bot, "TOKEN", "fake"),
            patch.object(bot, "OWNER", "42"),
            patch.object(bot, "gateway", self.gateway),
            patch.object(bot, "state", bot.DEFAULT.copy()),
            patch.object(bot, "waiting", False),
            patch.object(bot, "merge", []),
            patch.object(bot, "last", None),
            patch.object(bot, "active", None),
            patch.object(bot, "stop", threading.Event()),
            patch.object(bot.transport, "LOCAL", False),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        ctx = patch.object(bot, "api", return_value={"message_id":1})
        self.api = ctx.start()
        self.addCleanup(ctx.stop)

    def message(self, text="", **extra):
        self.key += 1
        self.gateway.message(self.key, dict(chat={"id":42,"type":"private"}, text=text, **extra))
        return self.api.call_args.kwargs if self.api.call_args else {}

    def keyboard(self, reply):
        return json.loads(reply["reply_markup"])["keyboard"]

    def opts(self):
        return self.store.get("preferences")["options"]

    def test_home_and_help(self):
        home = self.message("/start")
        self.assertEqual(self.keyboard(home), bot.HOME)
        self.assertEqual(sum(map(len,bot.HOME)),5)
        self.assertLess(len(home["text"]),230)
        self.assertNotIn("Gemini",home["text"])
        self.assertNotIn("Gemini",self.message("Помощь")["text"])
        self.assertEqual(self.keyboard(self.message("← Меню")),bot.HOME)

    def test_settings_and_old_aliases(self):
        self.assertEqual(self.keyboard(self.message("⚙️ Настройки")),bot.SETTINGS)
        for label, choice, key, value in [
            ("Режим","📖 Оригинал","mode","original"),
            ("Формат","DOCX","fmt","docx"),
            ("Язык","Ўзбек","lang","uzb_cyrl"),
        ]:
            menu=self.keyboard(self.message(label))
            self.assertIn(choice,[x for row in menu for x in row])
            self.message(choice)
            self.assertEqual(self.opts()[key],value)
        self.message("Страницы")
        self.message("2-5")
        self.assertEqual(self.opts()["spec"],"2-5")
        self.message("📚 Режим")
        self.message("📘 Для ИИ")
        self.assertEqual(self.opts()["mode"],"ai")
        self.message("Сброс")
        self.assertEqual(self.opts(),bot.DEFAULT)

    def test_all_tool_buttons_select_existing_operations(self):
        for label in bot.TOOL_MENU:
            self.message("/reset")
            menu=self.keyboard(self.message("🛠 Инструменты"))
            self.assertIn(label,[x for row in menu for x in row])
            self.message(label)
            self.assertEqual(self.opts()["op"],bot.OPS[bot.TOOL_LABELS.get(label,label)])

    def test_large_file_caption_preserved(self):
        reply=self.message(document={"file_name":"book.pdf","file_id":"f","file_size":25*1024**2},caption="/islam /lang uzb 2-5")
        self.assertIn("inline_keyboard",json.loads(reply["reply_markup"]))
        link=self.store.get(self.store.get("latest-link")+"/link")
        self.assertEqual(link["opts"]["mode"],"islam")
        self.assertEqual(link["opts"]["lang"],"uzb")
        self.assertEqual(link["opts"]["spec"],"2-5")
        self.assertFalse(link["opts"]["ai_check"])
        self.assertEqual(self.opts()["spec"],"")
        self.assertEqual(self.jobs,[])

    def test_upload_button_does_not_silently_discard_tool(self):
        self.message("Проба 3 страниц")
        reply=self.message(bot.HOME[0][0])
        self.assertEqual(self.keyboard(reply),bot.SETTINGS)
        self.assertIsNone(self.store.get("latest-link"))
        self.assertEqual(self.opts()["op"],"preview")

    def test_status_and_cancel(self):
        self.assertEqual(self.keyboard(self.message("Статус")),bot.HOME)
        job="a"*32
        self.store.put("latest",job)
        self.store.put(job+"/status",{"status":"50%"})
        self.store.put(job+"/request",{"document":"keep"})
        self.assertEqual(self.keyboard(self.message("Статус")),bot.BUSY)
        self.assertEqual(self.keyboard(self.message("Отмена")),bot.BUSY)
        self.assertTrue(self.store.get(job+"/cancel"))
        self.assertEqual(self.store.get(job+"/request"),{"document":"keep"})
        self.store.put(job+"/status",{"status":"Готово","end":"ok"})
        self.assertEqual(self.keyboard(self.message("Статус")),bot.HOME)

    def test_clear_only_unsubmitted_selection(self):
        self.message(bot.HOME[0][0])
        link=self.store.get("latest-link")
        self.message("Страницы")
        self.message("2-5")
        job="b"*32
        self.store.put("latest",job)
        self.store.put(job+"/status",{"status":"50%"})
        self.store.put(job+"/request",{"document":"keep"})
        self.message("/clear")
        self.assertIsNone(self.store.get("latest-link"))
        self.assertIsNotNone(self.store.get(link+"/link"))
        self.assertIsNone(self.store.get(job+"/cancel"))
        self.assertEqual(self.store.get(job+"/request"),{"document":"keep"})
        self.assertEqual(self.opts()["op"],"book")
        self.assertEqual(self.opts()["spec"],"")

    def test_small_document_and_disabled_ai(self):
        self.message(document={"file_name":"book.pdf","file_id":"f","file_size":1024})
        req=self.store.get(self.jobs[0]+"/request")
        self.assertEqual(req["opts"]["fmt"],"md")
        self.assertEqual(req["opts"]["mode"],"ai")
        self.assertFalse(req["opts"]["ai_check"])
        self.message("/aicheck")
        self.assertFalse(self.opts()["ai_check"])

    def test_progress_has_no_technical_noise(self):
        progress=bot.Progress(42,1)
        progress.page(50,100,{"step":"OCR","ocr":10,"hits":2,"issues":3,"start":0})
        message=self.api.call_args.kwargs["text"]
        self.assertIn("50%",message)
        self.assertIn("50 / 100",message)
        self.assertNotIn("OCR",message)
        self.assertNotIn("кэш",message)
