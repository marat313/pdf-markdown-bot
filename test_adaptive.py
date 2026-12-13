"""Font/layout-independent regression fixtures; no real user book is used."""
import unittest
from unittest.mock import patch
import pymupdf as pdf
import adaptive
import bot
import engine
import hadith_refs
import reading
import study
import vision
import checkrefs
from test_bot import noop


class AdaptiveTests(unittest.TestCase):
    def test_running_margins_and_relative_headings(self):
        for font, size in (("helv", 11), ("tiro", 15), ("cour", 9)):
            with pdf.open() as doc:
                for i in range(6):
                    page = doc.new_page()
                    page.insert_text((50, 25), "Repeated running title", fontsize=size, fontname=font)
                    page.insert_text((50, 130), f"Section {i+1}", fontsize=size*1.6, fontname=font)
                    page.insert_text((50, 180), "The original text contains a long sentence", fontsize=size, fontname=font)
                    page.insert_text((50, 180+size*1.25), "with its continuation on the next line.", fontsize=size, fontname=font)
                    page.insert_text((50, 810), str(i+1), fontsize=size, fontname=font)
                parts, *_ = engine.process(doc, list(range(len(doc))), bot.DEFAULT, noop)
                for i, body in parts:
                    self.assertIn("## Section " + str(i+1), body)
                    self.assertIn("sentence with its continuation", body)
                    self.assertNotIn("Repeated running title", body)
                    self.assertNotIn("|Col", body)

    def test_ruled_table_delegated(self):
        with pdf.open() as doc:
            p = doc.new_page()
            for x in (50, 180, 310):
                p.draw_line((x, 50), (x, 150))
            for y in (50, 100, 150):
                p.draw_line((50, y), (310, y))
            for x in (60, 200):
                for y in (70, 120):
                    p.insert_text((x, y), "Sample")
            self.assertIsNone(adaptive.render(p, set(), engine.suspect))

    def test_italic_comment_and_provenance(self):
        with pdf.open() as doc:
            p = doc.new_page()
            p.insert_text((50, 80), "Author's original statement with enough words.")
            p.insert_text((50, 130), "Commentary in a different style.", fontname="tiit")
            body = adaptive.render(p, set(), engine.suspect)
            self.assertIn("Author's original statement", body)
            self.assertIn("*Commentary in a different style.*", body)
            self.assertIn("<!-- PdfScan source page: 17 -->", engine.assemble([(16, body)], provenance=True))

    def test_dominant_script_and_arabic_noise(self):
        self.assertEqual(vision.language("O‘zbek tilidagi juda uzun matn va tushuntirishlar " + "كلام"), "uzb")
        self.assertEqual(vision.language("Русский текст с длинными предложениями " + "كلام"), "rus")
        self.assertEqual(vision.language("اللغة العربية جميلة وهذا نص عربي واضح"), "ara")
        self.assertGreater(reading.noise("قال 0000 ما منعك8 ألا تسجد"), reading.noise("قال ما منعك ألا تسجد"))

    def test_hadith_references_preserve_words(self):
        source = "قال رسول الله ﷺ\n\nSahih al-Buxoriy, 6018-hadis; Imom Muslim, 47-hadis; Абу Дауд № 123. Бухари 4/193."
        found = {(collection, n) for collection, n, _ in hadith_refs.candidates(source)}
        self.assertTrue({("bukhari", 6018), ("muslim", 47), ("abudawud", 123)} <= found, found)
        self.assertNotIn(("bukhari", 4), found)
        self.assertIn(source, study.prepare(source)[0])
        self.assertIn("не сверено", study.prepare(source)[0])

    def test_quran_quote_selected_without_rewriting(self):
        verse = "إِنَّ اللَّهَ غَفُورٌ رَحِيمٌ"
        source = verse + "\n\nA long translation in a separate paragraph.\n\nكلام آخر غير مطابق"
        self.assertEqual(study.choose_quote(source, [verse]), verse)
        self.assertIn("совпадает с огласовками", study.assess(verse, [verse]))

    def test_repeated_source_text_is_not_silently_removed(self):
        source = "كلام كلام [َ] كلام كلام\nكلام كلام [َ] كلام كلام"
        self.assertIn(source, study.prepare(source)[0])

    def test_unlabelled_quran_requires_unique_literal_match(self):
        quote = "إِنَّ اللَّهَ يَأْمُرُ بِالْعَدْلِ وَالْإِحْسَانِ وَإِيتَاءِ ذِي الْقُرْبَىٰ"
        text = "<!-- PdfScan source page: 17 -->\n\n" + quote
        verses = {(16, 90): quote + " وَيَنْهَىٰ عَنِ الْفَحْشَاءِ"}
        self.assertEqual(study.unlabelled_matches(text, verses), [((16, 90), 17)])
        verses[(1, 1)] = quote
        self.assertEqual(study.unlabelled_matches(text, verses), [])
