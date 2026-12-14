import os
import unittest
from concurrent.futures import ProcessPoolExecutor
from unittest.mock import patch, Mock
import multiprocessing
import perf
import pipeline
import quran_verify
import study


def crash_on_eight(index):
    if index == 7:
        os._exit(139)
    return index


class RecoveryTests(unittest.TestCase):
    def test_dead_child_affects_exactly_one_page(self):
        def factory():
            return ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"))
        rescue = Mock(side_effect=lambda n: n)
        self.assertEqual(list(pipeline.resilient(2, 0, 25, factory, rescue, crash_on_eight)), list(range(25)))
        rescue.assert_called_once_with(7)

    def test_cache_scoped_by_language_and_document(self):
        with patch("perf.subprocess.run", return_value=Mock(stdout=b"hello")) as run:
            perf.begin()
            for lang in ("ara", "ara", "rus"):
                perf.recognize(b"x", ["-l", lang], 10)
            self.assertEqual(run.call_count, 2)
            perf.begin()
            perf.recognize(b"x", ["-l", "ara"], 10)
            self.assertEqual(run.call_count, 3)

    def test_marks_and_boundaries(self):
        self.assertIn("огласовки", quran_verify.differences("مَلِكِ", "مَلَكِ"))
        self.assertEqual(quran_verify.differences("مَلِكِ", "مَلِكِ"), "")
        self.assertIn("границ", study.assess("إنالله", ["إن الله"]))
        self.assertIn("вне диапазона", study.prepare("Коран 2:999")[0])

    def test_marks_visible_in_export(self):
        verse = "إِنَّ اللَّهَ غَفُورٌ رَحِيمٌ"
        quote = verse.replace("غَ", "غُ")
        source = quote + "\n\nКоран 4:23"
        with patch.object(study.checkrefs, "database", return_value=({(4,23):verse}, {})), \
             patch.object(study.checkrefs, "number_references", return_value=source):
            text, _ = study.prepare(source)
        self.assertIn(quote, text)
        self.assertIn("⟦Q1?⟧", text)
        self.assertIn("различаются огласовки", text)
