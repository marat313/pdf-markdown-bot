"""Reference and fallback quality tests with synthetic, book-independent fixtures."""
import unittest
from unittest.mock import patch
import quran_verify
import reserve_policy
import study
import checkrefs
import hadith_refs


class UniversalQuality(unittest.TestCase):
    def test_exact_vocalized_excerpt(self):
        verse = "إِنَّ اللَّهَ غَفُورٌ رَحِيمٌ"
        quote = "إن الله غفور"
        self.assertEqual(quran_verify.excerpt(quote, verse), "إِنَّ اللَّهَ غَفُورٌ")
        self.assertIn("границы сверены", quran_verify.reference_note(4, 23, 23, quote, [verse]))
        self.assertNotIn("رَحِيمٌ", quran_verify.reference_note(4, 23, 23, quote, [verse]))
        self.assertIsNone(quran_verify.excerpt("غفور الله", verse))

    def test_ambiguous_partial_quote_not_extended_silently(self):
        verse = "إِنَّ اللَّهَ غَفُورٌ رَحِيمٌ"
        note = quran_verify.reference_note(4, 23, 23, "непрочитано", [verse], partial=True)
        self.assertIn("границы не подтверждены", note)
        self.assertIn(verse, note)
        self.assertEqual(quran_verify.reference_note(4, 23, 24, "", [verse, verse]), "")

    def test_canonical_text_near_reference(self):
        verse = "إِنَّ اللَّهَ غَفُورٌ رَحِيمٌ"
        # Test fixture only: artificial reference database; no claim about verse identity.
        db = {(4, 23): verse}
        original = "إن الله غفور\n\n(Нисо сураси, 23-оятдан)"
        with patch.object(checkrefs, "database", return_value=(db, {"нисо":4})), \
             patch("study.checkrefs.number_references", return_value=original + " [4:23]"):
            text, _ = study.prepare(original)
        self.assertIn(original, text)
        self.assertIn("Эталон совпавшего фрагмента", text)
        self.assertIn("اللَّهَ غَفُورٌ", text)
        self.assertIn("https://tanzil.net/#4:23", text)

    def test_hadith_source_without_number(self):
        text = "Текст хадиса (Бухорий ва\n Муслим ривояти). (Бухорий одоб ҳақида ёзган)."
        refs = hadith_refs.unnumbered(text)
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0][1], ("bukhari", "muslim"))
        self.assertIn("номер не установлен", hadith_refs.appendix(text)[0])

    def test_mixed_script_page_preserves_prose(self):
        raw = "Ушбу китобда инсоннинг яхши одоби ва тўғри сўзлаш ҳақида батафсил баён қилинган. قال الله □"
        bad_ocr = "Уш6у кито6да инcоннинr 5522 sўзлаш хакида قال الله"
        self.assertFalse(reserve_policy.prefer_ocr(raw, bad_ocr, 96))
        fixed = raw.replace("□", "")
        self.assertTrue(reserve_policy.prefer_ocr(raw, fixed, 85))
        self.assertFalse(reserve_policy.prefer_ocr(raw, raw.split("قال")[0], 95))
        self.assertTrue(reserve_policy.prefer_ocr("", "Recognized scanned document with many words.", 80))

    def test_geometry_based_repeat_margins(self):
        xml = '<html><page height="700"><line yMin="20" yMax="40"><word>Running title</word></line><line yMin="100" yMax="120"><word>Chapter one</word></line></page></html>'
        known = reserve_policy.margin_sample(xml)
        self.assertEqual(known, {("top", "running title")})
        text = "12 Running title\n\nFirst paragraph.\nSecond line.\nThird line.\nFourth line."
        self.assertNotIn("Running title", reserve_policy.remove_margins(text, known))
        self.assertIn("Running title", reserve_policy.remove_margins("Running title\nShort cover", known))
