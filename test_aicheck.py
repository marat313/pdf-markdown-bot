"""Offline tests for privacy, request limits, image-only inference and fallback."""
import base64
import io
import unittest
from unittest.mock import Mock, patch
from PIL import Image, ImageDraw
import aicheck
import arabic_quality as aq
import bot


class AICheck(unittest.TestCase):
    def fixture(self):
        src="قَóتِلُوهُمْ يُعَذِّبْهُمُ اللَّهُ"
        xml=f"""<pdf2xml><page width="500" height="700">
        <text left="40" top="100" width="420" height="20">Private surrounding prose.</text>
        <text left="60" top="165" width="380" height="30">{src}</text>
        <text left="40" top="250" width="420" height="20">Other private prose.</text>
        </page></pdf2xml>"""
        image=Image.new("L",(1000,1400),255)
        ImageDraw.Draw(image).rectangle((130,340,850,375),fill=0)
        return src,xml,image

    def test_select_and_crop_only_damaged_region(self):
        src,xml,image=self.fixture()
        body="Private surrounding prose.\n"+src+"\nOther private prose."
        regions=aicheck.select(body,xml)
        self.assertEqual(len(regions),1)
        idx,box,original,w,h=regions[0]
        self.assertEqual((idx,original),(1,src))
        with Image.open(io.BytesIO(aicheck.crop(image,box,w,h))) as crop:
            self.assertLess(crop.height,image.height/4)
            self.assertLess(crop.width,image.width)
        self.assertEqual(aicheck.select(body+"\n"+src,xml),[])
        self.assertEqual(aicheck.select(body.replace(src,"Clean passage"),xml),[])

    def test_daily_budget_is_shared_atomic_and_fail_closed(self):
        class Store:
            def __init__(self):
                self.keys=set()
            def put(self,key,value,once=False):
                assert once and value is True
                if key in self.keys:
                    return False
                self.keys.add(key)
                return True
        store=Store()
        with patch.object(aicheck,"PER_DAY",3):
            self.assertEqual([aicheck.claim_daily(store) for _ in range(5)],[True,True,True,False,False])
        self.assertEqual(len(store.keys),3)

    def test_disabled_never_calls_model(self):
        factory=Mock()
        reserve=Mock()
        with patch.dict("os.environ",{"PDFSCAN_AI_ENABLED":"0"}):
            parts=[(4,"A private book")]
            result,report=aicheck.review(parts,[4],None,b"PDF",reserve,Mock(),Mock(),factory=factory)
        self.assertEqual(result,parts)
        factory.assert_not_called()
        reserve.assert_not_called()

    def test_payload_contains_only_fixed_prompt_and_crop(self):
        session=Mock()
        session.post.return_value.status_code=200
        session.post.return_value.json.return_value={"candidates":[{"finishReason":"STOP","content":{"parts":[{"text":'{"text":"قال الله تعالى","readable":true}'}]}}]}
        self.assertEqual(aicheck.request(session,"https://example.invalid",b"cropped pixels"),"قال الله تعالى")
        kwargs=session.post.call_args.kwargs
        parts=kwargs["json"]["contents"][0]["parts"]
        self.assertEqual(parts[0]["text"],aicheck.PROMPT)
        self.assertEqual(base64.b64decode(parts[1]["inlineData"]["data"]),b"cropped pixels")
        self.assertFalse(kwargs["allow_redirects"])
        self.assertEqual(kwargs["json"]["generationConfig"]["maxOutputTokens"],1024)
        self.assertNotIn("tools",kwargs["json"])

    def test_review_preserves_original_and_never_uses_unflagged_pages(self):
        src,xml,image=self.fixture()
        parts=[(0,src),(3,src),(4,src),(5,src)]
        factory=Mock(return_value=(Mock(),"https://example.invalid"))
        infer=Mock(return_value="قَاتِلُوهُمْ يُعَذِّبْهُمُ اللَّهُ")
        reserve=Mock(return_value=True)
        with patch.dict("os.environ",{"PDFSCAN_AI_ENABLED":"1"}), \
             patch("aicheck.rr.layout",return_value=xml),patch("aicheck.render",return_value=image), \
             patch.object(aicheck,"PER_BOOK",1):
            result,report=aicheck.review(parts,[0,3,5],None,b"PDF",reserve,Mock(),Mock(),factory=factory,infer=infer)
        self.assertEqual(result[0],parts[0])
        self.assertEqual(result[2:],parts[2:])
        self.assertEqual(aq.strip_candidates(result[1][1]).strip(),src)
        self.assertIn("Стр. PDF 4",report)
        self.assertEqual(infer.call_count,1)
        self.assertEqual(reserve.call_count,1)

    def test_failed_api_keeps_original_and_stops(self):
        src,xml,image=self.fixture()
        parts=[(3,src),(4,src)]
        infer=Mock(side_effect=RuntimeError("sensitive exception"))
        with patch.dict("os.environ",{"PDFSCAN_AI_ENABLED":"1"}), \
             patch("aicheck.rr.layout",return_value=xml),patch("aicheck.render",return_value=image):
            result,report=aicheck.review(parts,[3,4],None,b"PDF",Mock(return_value=True),Mock(),Mock(),
                factory=Mock(return_value=(Mock(),"https://example.invalid")),infer=infer)
        self.assertEqual(result,parts)
        self.assertEqual(infer.call_count,1)
        self.assertIn("локальный результат сохранён",report)
        self.assertNotIn("sensitive exception",report)

    def test_command_is_opt_in(self):
        self.assertFalse(bot.DEFAULT["ai_check"])
        with patch.dict("os.environ",{"PDFSCAN_AI_ENABLED":"1"}):
            opts=bot.parse(dict(bot.DEFAULT),"/aicheck")
            self.assertTrue(opts["ai_check"])
            self.assertFalse(bot.parse(opts,"/aicheckoff")["ai_check"])
        with patch.dict("os.environ",{"PDFSCAN_AI_ENABLED":"0"}):
            with self.assertRaises(bot.InputError):
                bot.parse(dict(bot.DEFAULT),"/aicheck")
