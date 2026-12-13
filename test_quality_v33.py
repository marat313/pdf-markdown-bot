"""Regress source preservation and document-context Quran restoration."""
import unittest
from unittest.mock import patch
import arabic_quality
import checkrefs
import continuity
import quran_verify
import study
import tafsir_context


class QualityV33(unittest.TestCase):
    def test_bad_ocr_never_overwrites_usable_digital_arabic(self):
        verse="إِنَّ اللَّهَ غَفُورٌ رَحِيمٌ"
        original="إن الله غفور رحيم"
        wrong="إن الله غفور كريم"
        body=arabic_quality.pack_candidate(original,wrong)
        self.assertEqual(study.choose_quote(body,[verse],allow_alternative=True),original)
        self.assertEqual(arabic_quality.strip_candidates(body).strip(),original)
        self.assertNotIn(wrong,arabic_quality.strip_candidates(body))

    def test_exact_ocr_candidate_yields_vocalized_reference_without_data_loss(self):
        verse="إِنَّ اللَّهَ غَفُورٌ رَحِيمٌ"
        original="إن اللΣه غفور رحيóم"
        source=arabic_quality.pack_candidate(original,verse)+"\n\nКоран 4:23"
        with patch.object(checkrefs,"database",return_value=({(4,23):verse},{})), \
             patch("study.checkrefs.number_references",return_value=source):
            result,note=study.prepare(source)
        author=result.split(study.MARKER)[0]
        self.assertIn(original,author)
        self.assertIn(verse,author)
        self.assertIn("Вариантов OCR подтверждено",note)
        self.assertNotIn("PdfScan OCR candidate",result)

    def test_candidate_not_used_for_bare_unverified_number(self):
        verse="إِنَّ اللَّهَ غَفُورٌ رَحِيمٌ"
        source=arabic_quality.pack_candidate("كلام آخر مختلف",verse)+"\n\n[4:23]"
        with patch.object(checkrefs,"database",return_value=({(4,23):verse},{})), \
             patch("study.checkrefs.number_references",return_value=source):
            result,_=study.prepare(source)
        self.assertNotIn(verse,result)
        self.assertNotIn("PdfScan OCR candidate",result)

    def test_context_requires_explicit_title_range_and_ordered_headings(self):
        # Artificial reference database fixtures test identification, not Quran content.
        verses={(12,25):"قال الله تعالى", (12,26):"إن الله غفور رحيم"}
        source="## Yusuf surasining tafsiri\n\n(25-34-oyatlar)\n\n<!-- PdfScan source page: 5 -->\n\n## 25-oyat\n\nكلام غير واضح\n\nA translation.\n\n<!-- PdfScan source page: 9 -->\n\n## 26-oyat\n\nكلام آخر مختلف\n\nAnother translation."
        result=tafsir_context.label(source,verses,{},checkrefs.LIMITS)
        self.assertIn("Коран 12:25",result)
        self.assertIn("Коран 12:26",result)
        self.assertEqual(tafsir_context.label(result,verses,{},checkrefs.LIMITS),result)
        self.assertEqual(tafsir_context.label(source.replace("(25-34-oyatlar)",""),verses,{},checkrefs.LIMITS),source.replace("(25-34-oyatlar)",""))
        single=source.split("<!-- PdfScan source page: 9 -->")[0]
        self.assertEqual(tafsir_context.label(single,verses,{},checkrefs.LIMITS),single)

    def test_inline_reference_inserts_after_complete_sentence(self):
        verse="إِنَّ اللَّهَ غَفُورٌ رَحِيمٌ"
        source="The author cites Коран 4:23 and continues the explanation."
        with patch.object(checkrefs,"database",return_value=({(4,23):verse},{})), \
             patch("study.checkrefs.number_references",return_value=source):
            result,_=study.prepare(source)
        author=result.split(study.MARKER)[0]
        self.assertIn("and continues the explanation.",author)
        self.assertGreater(author.index(verse),author.index("explanation."))

    def test_short_inline_range_does_not_break_sentence(self):
        verses={(112,1):"قُلْ هُوَ اللَّهُ أَحَدٌ",(112,2):"اللَّهُ الصَّمَدُ"}
        source="Коран 112:1–2 and an explanation."
        with patch.object(checkrefs,"database",return_value=(verses,{})), \
             patch("study.checkrefs.number_references",return_value=source):
            result,_=study.prepare(source)
        author=result.split(study.MARKER)[0]
        self.assertIn("and an explanation.",author)
        self.assertGreater(author.index(verses[112,1]),author.index("explanation."))

    def test_sections_not_verse_or_footnotes(self):
        text="419-foyda\nAmallar niyat bilan\n\n25-oyat\n1. A footnote\n2"
        result=continuity.format_numbered_sections(text)
        self.assertIn("### 419-foyda",result)
        self.assertNotIn("### 25-oyat",result)
        self.assertIn("1. A footnote",result)

    def test_mixed_foreign_glyph_not_literal_match(self):
        self.assertEqual(study.assess("إن الله غفور رحيمΣ",["إِنَّ اللَّهَ غَفُورٌ رَحِيمٌ"]),"требуется сверка")

    def test_unknown_glyph_repair_preserves_readable_letters(self):
        source="ﺍǄǁﻐﺔ ﺍǄﻌﺮﺑﻴﺔ ﺟﻤﻴǁﺔ"
        self.assertTrue(arabic_quality.literal_glyph_repair(source,"اللغة العربية جميلة"))
        self.assertFalse(arabic_quality.literal_glyph_repair(source,"اللغة العربية جليلة"))
        self.assertFalse(arabic_quality.literal_glyph_repair(source,"اللغة الفارسية جميلة"))
        self.assertFalse(arabic_quality.literal_glyph_repair("وَلا يَحِيقُ المكΣر السيئ","واييق المكز السيخ"))
