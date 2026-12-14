"""Offline checks for the accepted-file message and continuous progress."""
import os
import threading
import unittest
from unittest.mock import patch, Mock

import requests
import bot
import cloud
from test_cloud import Bucket
from test_bot import document


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.store = cloud.Store(Bucket())
        self.jobs = []
        self.gateway = cloud.Gateway(self.store, self.jobs.append)
        for ctx in (
            patch.dict(os.environ, {"BOT_TOKEN":"fake", "PDFSCAN_AI_ENABLED":"0"}),
            patch.object(bot, "TOKEN", "fake"),
            patch.object(bot, "OWNER", "42"),
            patch.object(bot, "stop", threading.Event()),
            patch.object(bot, "counts", dict(done=0, failed=0, pages=0)),
            patch.object(bot, "last", None),
            patch.object(bot.transport, "LOCAL", False),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        ctx = patch.object(bot, "api", return_value={"message_id":77})
        self.api = ctx.start()
        self.addCleanup(ctx.stop)

    def request(self):
        return dict(document={"file_name":"test.pdf","file_id":"f","file_size":1024},
                    opts=bot.DEFAULT.copy())

    def test_notice_precedes_launch_and_is_idempotent(self):
        job = "a"*32
        def start(key):
            self.assertEqual(self.api.call_args.args[0], "sendMessage")
            self.assertIn("Файл принят", self.api.call_args.kwargs["text"])
            self.assertNotIn("reply_markup", self.api.call_args.kwargs)
            self.assertEqual(self.store.get(key+"/notice")["message_id"],77)
            self.jobs.append(key)
        self.gateway.start = start
        self.gateway.submit(job,self.request())
        self.gateway.submit(job,self.request())
        self.assertEqual(self.jobs,[job])
        self.assertEqual(self.api.call_count,1)

    def test_failed_notice_does_not_prevent_launch(self):
        job="b"*32
        self.api.side_effect=requests.Timeout()
        self.gateway.submit(job,self.request())
        self.assertEqual(self.jobs,[job])
        self.assertIsNotNone(self.store.get(job+"/request"))
        self.assertIsNone(self.store.get(job+"/notice"))

    def test_worker_updates_same_message_and_sends_result(self):
        job="c"*32
        self.gateway.submit(job,self.request())
        def convert(source,data,opts,tick,check,stage):
            tick(0,2,{})
            tick(1,2,{})
            tick(2,2,{})
            return [(0,"Chapter 1"),(1,"Chapter 2")],"test","",[],[]
        with patch.object(bot,"fetch",return_value=document(2)), \
             patch.object(bot.isolated,"convert",side_effect=convert):
            cloud.worker(self.store,job)
        calls=self.api.call_args_list
        edits=[c for c in calls if c.args[0]=="editMessageText"]
        self.assertTrue(edits)
        self.assertTrue(all(c.kwargs["message_id"]==77 for c in edits))
        self.assertTrue(any("Загружаю файл" in c.kwargs["text"] for c in edits))
        self.assertTrue(any("0%" in c.kwargs["text"] for c in edits))
        self.assertTrue(any("100%" in c.kwargs["text"] for c in edits))
        self.assertEqual(sum(c.args[0]=="sendMessage" for c in calls),1)
        self.assertEqual(sum(c.args[0]=="sendDocument" for c in calls),1)
        self.assertEqual(self.store.get(job+"/status")["end"],"ok")
        self.assertIsNone(self.store.get(job+"/notice"))

    def test_deleted_message_recovers_without_aborting(self):
        def answer(method,**kw):
            if method=="editMessageText" and kw["message_id"]==77:
                raise requests.HTTPError("message not found")
            return {"message_id":88}
        self.api.side_effect=answer
        p=bot.Progress(42,77)
        self.assertTrue(p.show("Обработка книги"))
        self.assertEqual(p.message_id,88)
        self.assertTrue(p.show("Готово"))
        self.assertEqual(self.api.call_args.kwargs["message_id"],88)

    def test_cancel_before_start_updates_notice(self):
        job="d"*32
        self.gateway.submit(job,self.request())
        self.store.put(job+"/cancel",True)
        with patch.object(bot,"fetch") as fetch:
            cloud.worker(self.store,job)
        fetch.assert_not_called()
        self.assertEqual(self.store.get(job+"/status")["end"],"cancel")
        self.assertIsNone(self.store.get(job+"/notice"))
        self.assertTrue(any(c.args[0]=="editMessageText" and "отменена" in c.kwargs["text"]
                            for c in self.api.call_args_list))

    def test_fast_terminal_progress_bypasses_throttle(self):
        with patch.object(bot.time,"monotonic",return_value=100):
            p=bot.Progress(42,77)
            p.page(0,100)
            p.page(1,100)
            p.page(100,100)
        edits=[c.kwargs["text"] for c in self.api.call_args_list if c.args[0]=="editMessageText"]
        self.assertEqual(len(edits),2)
        self.assertIn("100%",edits[-1])
        self.assertIn("Подготавливаю результат",edits[-1])


    def test_telegram_reply_keyboard_messages_cannot_be_edited(self):
        # Model the actual Telegram Bot API restriction missed by the old mock.
        messages={}
        edits=[]
        def telegram(method, **kw):
            if method=="sendMessage":
                mid=len(messages)+1
                messages[mid]=kw
                return {"message_id":mid}
            if method=="editMessageText":
                sent=messages[kw["message_id"]]
                if "keyboard" in __import__("json").loads(sent.get("reply_markup","{}")):
                    raise requests.HTTPError("message can't be edited")
                edits.append(kw["text"])
            return {"message_id":99}
        self.api.side_effect=telegram
        job="e"*32
        self.gateway.submit(job,self.request())
        def convert(source,data,opts,tick,check,stage):
            tick(0,2,{})
            tick(2,2,{})
            self.assertIn("100%",self.store.get(job+"/status")["status"])
            return [(0,"Chapter 1"),(1,"Chapter 2")],"test","",[],[]
        with patch.object(bot,"fetch",return_value=document(2)), \
             patch.object(bot.isolated,"convert",side_effect=convert):
            cloud.worker(self.store,job)
        self.assertEqual(len(messages),1)
        self.assertNotIn("reply_markup",messages[1])
        self.assertTrue(any("100%" in t for t in edits))
        self.assertTrue(any("Отправляю готовый файл" in t for t in edits))
        self.assertIn("Готово",edits[-1])
        self.assertEqual(self.store.get(job+"/status")["end"],"ok")

    def test_stage_and_terminal_status_force_refresh(self):
        job="f"*32
        p=cloud.Progress(self.store,job+"/")
        with patch.object(cloud.time,"monotonic",return_value=100):
            p.set_status("353 из 533 · 66%")
            p.set_status("400 из 533 · 75%")
            self.assertIn("66%",self.store.get(job+"/status")["status"])
            p.set_status("533 из 533 · 100%",force=True)
            self.assertIn("100%",self.store.get(job+"/status")["status"])
            p.set_status("Отправляю готовый файл…",force=True)
            self.assertIn("Отправляю",self.store.get(job+"/status")["status"])
