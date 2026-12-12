"""Integration checks with local PDF, Tesseract and simulated Telegram."""

from unittest.mock import patch
import io, zipfile, unittest, os
from PIL import Image, ImageDraw, ImageFont
import pymupdf as pdf
import bot, formats, engine, vision, checkrefs


def document(n=5):
    with pdf.open() as doc:
        for i in range(n):
            page = doc.new_page()
            page.insert_text((60, 30), "Common running title")
            page.insert_text((60, 120), f"Chapter {i + 1}", fontsize=18)
            page.insert_text(
                (60, 180),
                "The original digital text of a page with enough words to read.",
            )
        return doc.tobytes()


def noop(*args):
    pass


class Tests(unittest.TestCase):
    def test_formats(self):
        text = "# Глава\n\nЎзбекистон · Бишкек · العربية\n\n- text\n\n| A | B |\n|---|---|\n| 1 | 2 |"
        for fmt in bot.FORMATS:
            out = formats.export(text, fmt)
            assert len(out) > 30
            if fmt in ("epub", "docx"):
                assert "Ўзбекистон" in formats.upload_text(out, fmt)
            if fmt == "pdf":
                with pdf.open(stream=out, filetype="pdf") as d:
                    assert "Бишкек" in d[0].get_text()

    def test_ops(self):
        with pdf.open(stream=document(), filetype="pdf") as d:
            for op in ("split", "compress", "extract", "search"):
                suffix, data = formats.tools(d, [1, 3, 4], op, "eng", noop, 2)
                if suffix == "pdf":
                    with pdf.open(stream=data, filetype="pdf") as out:
                        assert len(out) == 3
                else:
                    assert len(zipfile.ZipFile(io.BytesIO(data)).namelist()) == 2
            parts, stats, report, src, bad = engine.process(
                d, list(range(5)), bot.DEFAULT, noop
            )
            text = engine.assemble(parts)
            assert "Chapter 4" in text and "running title" not in text, text[:300]
            assert engine.pages("1,3-4,5-", 5) == [0, 2, 3, 4]

    def test_refs(self):
        if not os.path.exists("q.txt"):
            self.skipTest("No Tanzil database")
        v, _ = checkrefs.database()
        assert "совпали буквы" in checkrefs.check(v[18, 19] + "\n\n(Kahf, 19)")[0]
        assert "22:39" in checkrefs.check("(Haj, 39–40)")[0]

    def test_ocr(self):
        font = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
        if not os.path.exists(font):
            self.skipTest("No test font")
        for lang, text in [
            ("uzb_cyrl", "Ўзбекистон ҳақида китоб"),
            ("uzb", "Kitob va ilm haqida"),
            ("rus", "Книга на русском языке"),
        ]:
            im = Image.new("L", (1000, 250), 255)
            ImageDraw.Draw(im).text(
                (40, 60), text, font=ImageFont.truetype(font, 55), fill=0
            )
            buf = io.BytesIO()
            im.save(buf, "PNG")
            with pdf.open(stream=formats.photo(buf.getvalue()), filetype="pdf") as d:
                result, score = vision.ocr(d[0], lang, True)
                assert text.split()[0].casefold() in result.casefold(), result
                with pdf.open(
                    stream=vision.ocr(d[0], lang, search=True), filetype="pdf"
                ) as scan:
                    assert scan[0].get_text().strip()
                assert formats.tools(d, [0], "images", lang, noop, 2)[0] == "zip"

    def test_arabic(self):
        with pdf.open() as d:
            page = d.new_page()
            page.insert_text((50, 60), "Uzbek text above")
            page.insert_htmlbox(
                (50, 100, 500, 200),
                '<div dir="rtl" style="font-size:26px">اللغة العربية جميلة</div>',
            )
            page.insert_text((50, 240), "Uzbek below")
            result, used = engine.arabic_blocks(page, True)
            assert used and "العربية" in result and "Uzbek below" in result, result

    def test_bot(self):
        with (
            patch.object(bot, "OWNER", "42"),
            patch.object(bot, "api", return_value={"message_id": 9}) as api,
            patch.object(bot, "fetch", return_value=document()),
        ):
            d = {"file_name": "book.pdf", "file_id": "example"}
            bot.handle({"chat": {"type": "private", "id": 43}, "document": d})
            assert bot.pending.empty()
            bot.handle(
                {
                    "chat": {"type": "private", "id": 42},
                    "document": d,
                    "caption": "/islam 1-3",
                }
            )
            item, opt = bot.pending.get_nowait()
            bot.pending.task_done()
            bot.convert_job(item, opt, {"status": "test"})
            assert (
                len([c for c in api.call_args_list if c.args[0] == "sendDocument"]) == 1
            ), api.call_args_list[-1]
            bot.convert_job([d, d], opt, {"status": "test"})
            assert any(
                c.kwargs.get("files", {}).get("document", [""])[0] == "merged.pdf"
                for c in api.call_args_list
            )
            bot.stop.set()
            bot.convert_job(item, opt, {"status": "test"})
            bot.stop.clear()
            assert "Остановлено" in api.call_args_list[-1].kwargs["text"]

    def test_long_book(self):
        with pdf.open(stream=document(257), filetype="pdf") as doc:
            parts, *_ = engine.process(doc, list(range(257)), bot.DEFAULT, noop)
            text = engine.assemble(parts)
            assert (
                len(parts) == 257 and "<!-- page" not in text and "Chapter 256" in text
            )

    def test_tables(self):
        with pdf.open() as doc:
            page = doc.new_page()
            for x in [50, 180, 310]:
                page.draw_line((x, 50), (x, 150))
            for y in [50, 100, 150]:
                page.draw_line((50, y), (310, y))
            for x in [60, 200]:
                for y in [70, 120]:
                    page.insert_text((x, y), "Sample")
            _, data = formats.tools(doc, [0], "tables", "eng", noop, 2)
            assert b"Sample" in zipfile.ZipFile(io.BytesIO(data)).read("1-1.csv")

    def test_controls(self):
        opt = bot.parse(dict(bot.DEFAULT), "/islam /lang uzb 13,50-55")
        assert opt["mode"] == "islam" and opt["lang"] == "uzb"
        assert bot.parse(opt, "/from 51")["spec"] == "51-"
        assert engine.reflow("An ordinary long line of prose\nwithout a break.", set())[
            0
        ].endswith("prose without a break.")
        assert "аль-Бухари" in engine.reflow("аль-Бухари", set())[0]
        self.assertRaises(engine.InputError, engine.pages, "3-2", 5)
        assert "o‘rtasidagi" in engine.clean_text("oвЂ□rtasidagi")
        assert (
            len(
                zipfile.ZipFile(
                    io.BytesIO(engine.chunks("# A\n\n# B", "chapters", 500))
                ).namelist()
            )
            == 2
        )

    def test_cross_language_pdf(self):
        with pdf.open() as doc:
            examples = [
                ("Surah Al-Baqarah, verse 255", "2:255"),
                ("(Anfol surasi, 60-oyat)", "8:60"),
                ("Сура «Аль-Кахф», аяты 9–12", "18:9–12"),
                ("(سورة البقرة، الآية ٢٥٥)", "2:255"),
                ("[الكهف: ١٩]", "18:19"),
                ("Bakara Suresi, 255. ayet", "2:255"),
                ("Бакара сүрөсү, 255-аят", "2:255"),
            ]
            for t, _ in examples:
                doc.new_page().insert_htmlbox(
                    (50, 50, 530, 320), '<div dir="auto">' + t + "</div>"
                )
            parts, *_ = engine.process(doc, list(range(len(doc))), bot.DEFAULT, noop)
            for i, body in parts:
                self.assertIn(
                    "[" + examples[i][1] + "]", checkrefs.number_references(body)
                )
            self.assertIn("٢٥٥", parts[3][1])
            self.assertIn("١٩", parts[4][1])

    def test_multilingual(self):
        import citations

        f = checkrefs.number_references
        for row in (
            citations.AR,
            citations.EN,
            citations.CY,
            citations.UZ,
            citations.TR,
            citations.RU,
        ):
            for n, name in enumerate(row.split(), 1):
                source = f"({name}, 1)"
                self.assertEqual(f(source), source + f" [{n}:1]")
        for source, label in [
            ("Сура «Аль-Кахф», аяты 9–12", "18:9–12"),
            ("(сура 2, аят 255)", "2:255"),
            ("Surah Al-Baqarah, verse 255", "2:255"),
            ("(سورة البقرة، الآية ٢٥٥)", "2:255"),
            ("[الكهف: ١٩]", "18:19"),
            ("سوره بقره، آیه ۲۵۵", "2:255"),
            ("Бақара сүресі, 255-аят", "2:255"),
            ("Бакара сүрөсү, 255-аят", "2:255"),
            ("Bakara Suresi, 255. ayet", "2:255"),
            ("(Anfol surasi, 60-oyat)", "8:60"),
            ("(Каҳф,\n13–14)", "18:13–14"),
        ]:
            self.assertEqual(f(source), source + f" [{label}]")
            self.assertEqual(f(f(source)), f(source))
        for t in [
            "Коран 2:255",
            "[١٨:١٩]",
            "(Каҳф, 111)",
            "(Бухари, 12)",
            "2026/12/12",
            "(Nur, 500)",
        ]:
            self.assertEqual(f(t), t)

    def test_verse_marker(self):
        if not os.path.exists("q.txt"):
            self.skipTest("Tanzil unavailable")
        f = checkrefs.number_references
        src = "قُلْ هُوَ اللَّهُ أَحَدٌ"
        for marker in ["۝١", "﴿١﴾", "(1)", "[۱]"]:
            text = src + " " + marker
            self.assertEqual(f(text), text + " [112:1]")
            self.assertEqual(f(f(text)), f(text))
        for text in [src, src + " ۝٢", "فَبِأَيِّ آلَاءِ رَبِّكُمَا تُكَذِّبَانِ ۝١", "(255)"]:
            self.assertEqual(f(text), text)

    def test_quality(self):
        import study, reading

        self.assertEqual(
            study.cleanup("Ўзбeкистон Рeспубликаси\nбилан\nбоғлиқ"),
            "Ўзбекистон Республикаси билан боғлиқ",
        )
        self.assertEqual(study.cleanup("**I боб. Кириш**"), "## I боб. Кириш")
        self.assertEqual(study.cleanup("**_________________**"), "")
        self.assertIn("1. Изоҳ", study.cleanup("Шарҳ:\n1 [94:1]. Изоҳ"))
        self.assertNotIn("[94:1]", checkrefs.number_references("Шарҳ:\n1. Изоҳ"))
        self.assertIn("[94:1]", checkrefs.number_references("(Шарҳ, 1)"))
        self.assertIn("[3:85]", checkrefs.number_references("(Оли имрон .85)"))
        bad = "كلام كلام [َ] كلام كلام"
        self.assertEqual(study.cleanup(bad + "\n" + bad), bad)
        with patch.object(engine, "recognize", side_effect=[bad, "السلام عليكم"]) as fn:
            self.assertEqual(
                reading.best_arabic(None, pdf.Rect(0, 0, 200, 30), fn), "السلام عليكم"
            )
        with patch.object(checkrefs, "database", side_effect=OSError):
            body, note = study.prepare("Hello (Kahf, 19)")
            self.assertIn("недоступна", note)
            self.assertNotIn("⟦Q", body)

    def test_verified_markdown(self):
        import study

        if not os.path.exists("q.txt"):
            self.skipTest("Tanzil unavailable")
        v, _ = checkrefs.database()
        quote = " ".join(v[24, i] for i in (47, 48, 50))
        result, note = study.prepare(quote + "\n\n(Нур. 47-51)")
        author, app = result.split(study.MARKER)
        self.assertIn(quote, author)
        self.assertNotIn(v[24, 49], author)
        self.assertIn("49, 51", app)
        self.assertIn(v[24, 49], app)
        self.assertIn("https://tanzil.net/#24:47", app)
        self.assertEqual(study.prepare(result)[0], result)
        self.assertIn("совпадает с огласовками", study.assess(v[4, 105], [v[4, 105]]))
        self.assertIn("требуется", study.assess("فهو منهم", [v[5, 51]]))

    def test_original(self):
        self.assertEqual(bot.DEFAULT["mode"], "ai")
        self.assertEqual(
            bot.parse(dict(bot.DEFAULT, mode="max"), "/original /md")["mode"],
            "original",
        )
        f = checkrefs.number_references
        pairs = [
            ("(Каҳф, 13–14)", " [18:13–14]"),
            ("(Моида сураси, 51-оят)", " [5:51]"),
            ("Анфол сурасининг 7-оятида", " [8:7]"),
            ("(Ғофир сураси, 28-оят)", " [40:28]"),
            ("(Бақара, 287)", ""),
            ("(Каҳф, 14–13)", ""),
            ("(18:19)", ""),
            ("(Саҳиҳ ал-Бухорий 7149-ҳадис)", ""),
            ("(Нур, 2, 4)", ""),
            ("(Каҳф, 13–14) [18:13–14]", ""),
        ]
        for label, suffix in pairs:
            self.assertEqual(f(label), label + suffix)
            self.assertEqual(f(f(label)), f(label))
        quote = "وَمَن يَتَوَلَّهُمْ مِنكُمْ فَهُوَ مِنْهُمْ"
        self.assertEqual(f(quote), quote)
        with patch.object(checkrefs, "database", side_effect=OSError):
            self.assertEqual(f(quote + " (Моида, 51)"), quote + " (Моида, 51) [5:51]")

    def test_visual_runs(self):
        import glyphs

        box = pdf.Rect(50, 10, 160, 50)

        def run(codes, y):
            return {
                "font": "Scheherazade-Bold",
                "size": 18,
                "chars": [
                    (ord(c), g, (x, y), (x, y, x + 4, y + 12))
                    for x, (c, g) in enumerate(codes, 43)
                ],
            }

        lines = [
            run([("�", 1341), ("َ", 1075), ("�", 1330), (" ", 3), ("ا", 273)], 20),
            run([("�", 732), ("و", 281)], 44),
        ]
        assert glyphs.decode(lines, box) == "ا لَا ون"
        lines[0]["chars"][1] = (ord("X"), 1075, (44, 20), (44, 20, 48, 32))
        assert glyphs.decode(lines, box) is None

    def test_raster_quote(self):
        with pdf.open() as doc:
            p = doc.new_page()
            p.insert_htmlbox(
                (50, 110, 500, 200),
                '<div dir="rtl" style="font-size:26px">اللغة العربية جميلة</div>',
            )
            data = p.get_pixmap(
                matrix=pdf.Matrix(4, 4), clip=pdf.Rect(316, 100, 510, 155)
            ).tobytes()
            p = doc.new_page()
            p.insert_text((50, 80), "Before")
            p.insert_image((316, 100, 510, 155), stream=data)
            p.insert_text((50, 190), "After")
            parts, *_ = engine.process(doc, [1], bot.DEFAULT, noop)
            text = engine.assemble(parts)
            assert text.index("Before") < text.index("العربية") < text.index("After"), (
                text
            )

    def test_book_layout(self):
        import reading

        with pdf.open() as doc:
            p = doc.new_page()
            p.insert_text((50, 80), "Digital text before quotation.")
            p.insert_htmlbox(
                (50, 110, 500, 200),
                '<div dir="rtl" style="font-size:26px">اللغة العربية جميلة</div>',
            )
            p.insert_text((50, 240), "Digital text below quotation.")
            text = reading.reconstruct(p, engine.recognize, [], True)
            assert "before quotation" in text and "below quotation" in text
            assert "العربية" in text and "data:image" not in text, text
            assert r"\n" not in engine.assemble([(8, text)])
            assert (
                "2:171" in checkrefs.check("(Бақара, 171)")[0]
                if os.path.exists("q.txt")
                else True
            )
            assert not checkrefs.check("2,7 37 10") if os.path.exists("q.txt") else True


if __name__ == "__main__":
    unittest.main()
