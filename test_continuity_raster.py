"""Document-level continuity and targeted raster OCR regression tests."""
import unittest
from unittest.mock import Mock, patch
from PIL import Image, ImageDraw
import continuity
import raster_regions
import reserve


class ContinuityAndRaster(unittest.TestCase):
    def test_learn_margins_and_keep_verse_numbers(self):
        parts = []
        for i in range(10):
            body = f"{i+1}\nRunning book title\n\nThis page contains the original author's prose.\nA separate sentence remains intact.\nThird paragraph with its own content."
            parts.append((i,body))
        clean, removed = continuity.clean_parts(parts)
        self.assertEqual(removed,20)
        self.assertEqual(len(clean),10)
        self.assertIn("This page contains",clean[0][1])
        self.assertNotIn("Running book title",clean[0][1])
        parts[5] = (5,"6\nإِنَّ اللَّهَ غَفُورٌ رَحِيمٌ\n\nA translation of the preceding quotation.\nSecond line of explanation.\nAnother paragraph.")
        clean,_ = continuity.clean_parts(parts)
        self.assertTrue(clean[5][1].startswith("6\n"))
        self.assertIn("إِنَّ اللَّهَ",clean[5][1])

    def test_merge_continuations_without_losing_page_identity(self):
        body = "<!-- PdfScan source page: 1 -->\n\nHere the author begins a long unfinished sentence\n\n<!-- PdfScan source page: 2 -->\n\nand continues it on the next page.\n\n<!-- PdfScan source page: 3 -->\n\n## A new chapter"
        text,count = continuity.merge_boundaries(body)
        self.assertEqual(count,1)
        self.assertIn("sentence <!-- PdfScan source page: 2 --> and continues",text)
        self.assertIn("\n\n<!-- PdfScan source page: 3 -->\n\n##",text)
        self.assertEqual(continuity.merge_boundaries(body.replace("page: 2","page: 9"))[1],0)

    def test_do_not_join_footnote_or_arabic(self):
        for end in ("1. A numbered footnote without punctuation", "The author cites إِنَّ اللَّهَ", "## A separate chapter heading"):
            body = f"<!-- PdfScan source page: 1 -->\n\n{end}\n\n<!-- PdfScan source page: 2 -->\n\ncontinues with lowercase prose"
            self.assertEqual(continuity.merge_boundaries(body)[1],0)

    def test_single_words_reconstructed_without_guessing(self):
        source = "Hozir\nham\nshunday\ngapirish\nmumkin:\n\n«Keyingi jumla»."
        result,n = continuity.join_single_words(source)
        self.assertEqual(n,4)
        self.assertIn("Hozir ham shunday gapirish mumkin:",result)
        self.assertEqual(continuity.join_single_words("A\nB\nC\nD")[0],"A\nB\nC\nD")

    @staticmethod
    def fixture(overlaid=False):
        first = "The author introduces a quotation:"
        second = "The next paragraph contains its translation."
        xml = f"""<pdf2xml><page width="500" height="700">
        <text left="50" top="130" width="350" height="20">{first}</text>
        <image left="100" top="165" width="300" height="70" src="ignore.png"/>
        <text left="50" top="250" width="400" height="20">{second}</text>
        </page></pdf2xml>"""
        if overlaid:
            xml = xml.replace("</page>",'<text left="100" top="180" width="280" height="20">Decorative background with digital text</text></page>')
        image = Image.new("L",(1000,1400),255)
        ImageDraw.Draw(image).rectangle((220,350,770,435),fill=0)
        return first+"\n\n"+second,image,xml

    def test_raster_only_inserted_between_matching_anchors(self):
        raw,image,xml = self.fixture()
        recognize = Mock(return_value=("إِنَّ اللَّهَ غَفُورٌ رَحِيمٌ",91))
        text,n,attempts = raster_regions.recover(raw,image,xml,recognize)
        self.assertEqual((n,attempts),(1,1))
        self.assertEqual(recognize.call_count,1)
        self.assertIn(raw.splitlines()[0],text)
        self.assertIn(raw.splitlines()[-1],text)
        self.assertIn("إِنَّ اللَّهَ",text)
        crop,lang,psm = recognize.call_args.args
        self.assertEqual(lang,"ara")
        self.assertLess(crop.height,image.height)
        self.assertLess(crop.width,image.width)

    def test_overlaid_decorations_and_uncertain_order_not_ocrd(self):
        raw,image,xml = self.fixture(overlaid=True)
        recognize = Mock(return_value=("إِنَّ اللَّهَ غَفُورٌ رَحِيمٌ",91))
        self.assertEqual(raster_regions.recover(raw,image,xml,recognize),(raw,0,0))
        recognize.assert_not_called()
        raw,image,xml = self.fixture()
        reversed_raw = "\n\n".join(reversed(raw.split("\n\n")))
        self.assertEqual(raster_regions.recover(reversed_raw,image,xml,recognize),(reversed_raw,0,0))
        recognize.assert_not_called()

    def test_low_confidence_raster_does_not_replace_text(self):
        raw,image,xml = self.fixture()
        text,n,attempts = raster_regions.recover(raw,image,xml,Mock(return_value=("كلام 0000",99)))
        self.assertEqual((text,n,attempts),(raw,0,1))
