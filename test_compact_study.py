"""Regression checks for source-preserving, compact Quran and hadith annotation."""
import unittest
from unittest.mock import patch
import citations
import checkrefs
import hadith_refs
import quran_verify
import study
import reserve_policy


class CompactStudy(unittest.TestCase):
    def test_explicit_multilingual_ranges_and_aliases(self):
        for source, label in [
            ("(Toha surasi, 131-oyat)", "20:131"),
            ("(Qasos surasi, 29-oyatdan)", "28:29"),
            ("(Mutoffifin surasi, 7–8-oyatlar)", "83:7–8"),
            ("Каҳф сурасининг 60-оятидан 82-оятигача", "18:60–82"),
            ("Kahf surasining 60-oyatidan 82-oyatigacha", "18:60–82"),
        ]:
            with self.subTest(source=source):
                result = citations.label(source, {}, checkrefs.LIMITS)
                self.assertEqual(result, source + f" [{label}]")
                self.assertEqual(citations.label(result, {}, checkrefs.LIMITS), result)

    def test_rtl_reversal_is_confirmed_only_by_literal_span(self):
        verse = "إِنَّ اللَّهَ يَأْمُرُ بِالْعَدْلِ وَالْإِحْسَانِ"
        quote = "والإحسان بالعدل يأمر الله إن"
        self.assertEqual(quran_verify.matched_excerpt(quote, verse), (verse, "rtl"))
        self.assertEqual(quran_verify.matched_excerpt(quote + " 0000", verse), (None, ""))
        self.assertEqual(quran_verify.matched_excerpt("إن الله 44 يأمر بالعدل والإحسان", verse), (None, ""))
        self.assertEqual(quran_verify.matched_excerpt("والإحسان بالعدل يكره الله إن", verse), (None, ""))

    def test_uncertain_reference_inserted_as_separate_canonical_note(self):
        verse = "إِنَّ اللَّهَ غَفُورٌ رَحِيمٌ"
        source = "كلام مختلف تماما\n\n(Нисо сураси, 23-оятдан)\n\nДругой абзац.\n\n(Нисо сураси, 23-оятдан)"
        labelled = source.replace("23-оятдан)", "23-оятдан) [4:23]")
        with patch.object(checkrefs, "database", return_value=({(4,23):verse}, {"нисо":4})), \
             patch("study.checkrefs.number_references", return_value=labelled):
            text, note = study.prepare(source)
        author, appendix = text.split(study.MARKER)
        self.assertEqual(author.count(verse), 2)
        self.assertIn("границы не подтверждены", author)
        self.assertNotIn(verse, appendix)
        self.assertIn("كلام مختلف تماما", author)
        self.assertIn("Расхождений — 1", note)

    def test_ambiguous_numeric_reference_does_not_add_quran(self):
        source = "A citation to a different book [4:23]"
        verse = "إِنَّ اللَّهَ غَفُورٌ رَحِيمٌ"
        with patch.object(checkrefs, "database", return_value=({(4,23):verse}, {})), \
             patch("study.checkrefs.number_references", return_value=source):
            text, _ = study.prepare(source)
        self.assertNotIn(verse, text)
        self.assertNotIn("⟦Q", text)

    def test_quote_selection_stays_on_current_page(self):
        source = "كلام عربي قديم\n\n<!-- PdfScan source page: 12 -->\n\nTranslation without an Arabic quote"
        self.assertEqual(study.quote_candidates(source), [])
        self.assertEqual(len(study.quote_candidates("كلام أول\n\nكلام ثان")), 2)

    def test_individual_hadith_occurrences_with_page(self):
        source = "<!-- PdfScan source page: 7 -->\n(Бухорий ривояти). (Бухорий ривояти).\n<!-- PdfScan source page: 8 -->\n(Доримий ривояти). (Ҳоким ривояти)."
        report, count = hadith_refs.appendix(source)
        self.assertEqual(count, 4)
        self.assertEqual(report.count("стр. PDF 7"), 2)
        self.assertEqual(report.count("стр. PDF 8"), 2)
        self.assertIn("darimi", report)
        self.assertIn("hakim", report)

    def test_heading_requires_unique_same_page_match(self):
        verse = "إِنَّ اللَّهَ يَأْمُرُ بِالْعَدْلِ وَالْإِحْسَانِ"
        source = "## 90-oyat\n\n" + verse + "\n\nA translation."
        result = citations.heading_labels(source, {(16,90):verse})
        self.assertIn(verse + " [16:90]", result)
        self.assertEqual(citations.heading_labels(result, {(16,90):verse}), result)
        self.assertEqual(citations.heading_labels(source, {(16,90):verse,(4,90):verse}), source)
        source = "90-oyat\n\n<!-- PdfScan source page: 8 -->\n\n" + verse
        self.assertEqual(citations.heading_labels(source, {(16,90):verse}), source)

    def test_fallback_headings_need_relative_geometry_and_exact_text(self):
        heading = "An independent chapter"
        body = [f"This is a regular line of body text and it continues {i}." for i in range(4)]
        rows = [f'<line yMin="100" yMax="118"><word>{heading}</word></line>']
        rows += [f'<line yMin="{160+i*15}" yMax="{170+i*15}"><word>{value}</word></line>' for i,value in enumerate(body)]
        xml = '<html><page height="700">' + "".join(rows) + '</page></html>'
        source = "\n".join([heading] + body)
        result = reserve_policy.format_headings(source, xml)
        self.assertIn("## " + heading, result)
        for value in body:
            self.assertIn(value, result)
        self.assertNotIn("## ", reserve_policy.format_headings(source.replace(heading, "Different text"), xml))
