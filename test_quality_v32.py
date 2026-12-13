"""Regression fixtures for document-wide cleanup and mixed-script corruption."""
import unittest
from unittest.mock import Mock, patch
from PIL import Image, ImageDraw
import arabic_quality
import continuity
import raster_regions
import reading
import quran_verify
import study
import checkrefs
import hadith_refs


class QualityV32(unittest.TestCase):
    def test_detect_mixed_glyphs_not_legitimate_prose(self):
        for text in ("قَóتِلُوهُمْ يُعَذِّبْهُمُ اللَّهُ بِأَيْدِيكُم", "قُلْ òԸِنَّ صَ Σَ تِي وَ نُسُكِي"):
            self.assertTrue(arabic_quality.corrupt(text))
            self.assertGreaterEqual(reading.noise(text), 5)
        for text in ("Расулуллоҳ ﷺнинг суннатидаги далиллар", "This passage contains قال الله and its explanation.", "قَالَ اللَّهُ تَعَالَى"):
            self.assertFalse(arabic_quality.corrupt(text))

    def test_regional_correction_preserves_digits_and_symbols(self):
        source = "قَóتِلُوهُمْ يُعَذِّبْهُمُ اللَّهُ ١٤"
        candidate = "قَاتِلُوهُمْ يُعَذِّبْهُمُ اللَّهُ 14"
        self.assertTrue(arabic_quality.suitable(source,candidate))
        self.assertFalse(arabic_quality.suitable(source,candidate.replace("14","")))
        self.assertFalse(arabic_quality.suitable(source,candidate.replace("14","15")))
        self.assertFalse(arabic_quality.suitable(source+" ۝",candidate))

    def test_local_header_repeats_and_preserve_unique_chapter(self):
        parts = []
        for i in range(60):
            title = "A short running title" if i in (12,14,16,18) else f"Unique title {chr(65+i//26)}{chr(65+i%26)}"
            if i == 11:
                title = "## A short running title"
            body = title + "\n\nThis sentence has  two spaces.\nAnother paragraph has its own sentence.\nThe original text is not deleted.\nFinal paragraph."
            parts.append((i,body))
        clean,removed = continuity.clean_parts(parts)
        self.assertEqual(removed,4)
        self.assertIn("## A short running title",clean[11][1])
        self.assertIn("Unique title AT",clean[19][1])
        self.assertIn("This sentence has two spaces.",clean[12][1])
        self.assertNotIn("A short running title",clean[12][1])

    def test_spacing_protects_arabic_tables_and_markdown_breaks(self):
        text = "This  is a long line.  \nقال  الله تعالى\n| A  | B |\n    indented  sample\n~~~\nA  long code sample\n~~~"
        expected = "This is a long line.  \nقال  الله تعالى\n| A  | B |\n    indented  sample\n~~~\nA  long code sample\n~~~"
        self.assertEqual(continuity.normalize_prose_spaces(text),expected)

    def test_damaged_text_crop_only(self):
        first = "This is the original introduction."
        last = "The original translation follows."
        src = "قَóتِلُوهُمْ يُعَذِّبْهُمُ اللَّهُ 14"
        correct = "قَاتِلُوهُمْ يُعَذِّبْهُمُ اللَّهُ 14"
        xml = f"""<pdf2xml><page width="500" height="700">
        <text left="50" top="100" width="350" height="20">{first}</text>
        <text left="80" top="165" width="340" height="30">{src}</text>
        <text left="50" top="250" width="350" height="20">{last}</text>
        </page></pdf2xml>"""
        image = Image.new("L",(1000,1400),255)
        ImageDraw.Draw(image).rectangle((170,340,820,370),fill=0)
        raw = first+"\n\n"+src+"\n\n"+last
        ocr = Mock(return_value=(correct,90))
        result,n,attempts = raster_regions.recover_corrupt(raw,image,xml,ocr)
        self.assertEqual((n,attempts),(1,1))
        # Unverified OCR is now a candidate, never a destructive replacement.
        self.assertEqual(arabic_quality.strip_candidates(result),raw)
        self.assertIn(correct,[arabic_quality.unpack_candidate(line) for line in result.splitlines()])
        self.assertLess(ocr.call_args.args[0].height,image.height)
        self.assertEqual(raster_regions.recover_corrupt(raw,image,xml,Mock(return_value=(correct[:-2],90))),(raw,0,1))

    def test_explicit_ranges_and_bold_reference(self):
        verses = ["قُلْ هُوَ اللَّهُ أَحَدٌ", "اللَّهُ الصَّمَدُ"]
        note = quran_verify.range_note(112,1,2,"",verses,True)
        self.assertIn("границы исходной цитаты не подтверждены",note)
        self.assertTrue(all(v in note for v in verses))
        self.assertEqual(quran_verify.range_note(112,1,2,"",verses,False),"")
        source = "**(Ихлос сураси, 1-оят) [112:1]**"
        with patch.object(checkrefs,"database",return_value=({(112,1):verses[0]}, {"ихлос":112})), \
             patch("study.checkrefs.number_references",return_value=source):
            result,_ = study.prepare(source)
        self.assertIn(verses[0],result.split(study.MARKER)[0])

    def test_nasai_alias(self):
        report,n = hadith_refs.appendix("(Аҳмад ва Насоий ривояти).")
        self.assertEqual(n,1)
        self.assertIn("ahmad, nasai",report)
