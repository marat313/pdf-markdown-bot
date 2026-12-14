"""Last-resort reader. All PDF parsing runs in independent Poppler processes."""

from concurrent.futures import ThreadPoolExecutor
import pipeline
import io
import os
import re
import subprocess
from collections import Counter
from xml.etree.ElementTree import ParseError
from PIL import Image
import engine
import vision
import reserve_policy
import raster_regions
import arabic_quality

ERRORS = (OSError, ValueError, subprocess.SubprocessError, RuntimeError)


def call(*args):
    return subprocess.run(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=90,
        check=True,
        env=dict(os.environ, LC_ALL="C"),
    ).stdout


def read(path, i, opt, illustrated):
    page = str(i + 1)
    bounds = ("-f", page, "-l", page)
    raw = ""
    try:
        text = call(
            "pdftotext", *bounds, "-layout", "-nopgbrk", "-enc", "UTF-8", path, "-"
        ).decode()
        text = reserve_policy.normalize(text)
        raw = engine.clean_text(
            "\n".join(line.strip() for line in text.splitlines()).strip()
        )
    except ERRORS:
        pass
    flags = []
    regional = raw
    recovered = 0
    bad = not raw or engine.suspect(raw)
    if not bad and not illustrated and opt["mode"] != "ocr":
        return engine.reflow(raw, set())[0], False, flags
    try:
        image = call(
            "pdftoppm",
            *bounds,
            "-singlefile",
            "-scale-to",
            "3100",
            "-gray",
            path,
        )
        with Image.open(io.BytesIO(image)) as im:
            if im.getextrema() == (255, 255) and not raw:
                return "", False, ["пустая страница"]
            damaged = any(arabic_quality.corrupt(line) for line in raw.splitlines())
            if raw and len(raw) >= 100 and (illustrated or damaged) and opt["mode"] not in ("ocr", "fast"):
                try:
                    xml = raster_regions.layout(path, i+1)
                    regional, recovered, attempted = raster_regions.recover_corrupt(raw, im, xml, vision.read) if damaged else (raw, 0, 0)
                    if recovered:
                        flags.append(f"локальный OCR повреждённой арабской кодировки — {recovered}; сверить")
                    if attempted > recovered:
                        flags.append("не все повреждённые арабские строки восстановлены")
                    regional, images_read, attempted = raster_regions.recover(regional, im, xml, vision.read) if illustrated else (regional, 0, 0)
                    recovered += images_read
                    if images_read:
                        flags.append(f"арабский OCR отдельных изображений — {images_read}; сверить")
                    if attempted > images_read:
                        flags.append("не все изображения распознаны уверенно")
                    if not bad or recovered:
                        # Keep valid prose, even when a raster fragment cannot
                        # be placed. Do not OCR the entire digital page again.
                        if illustrated:
                            flags.append("сверить изображения с оригиналом")
                        return engine.reflow(regional, set())[0], bool(recovered), flags
                except (*ERRORS, ParseError, KeyError, TypeError):
                    flags.append("анализ изображений недоступен")
            lang = "ara" if opt["mode"] == "ara" else opt["lang"]
            if lang == "auto" and len(raw) >= 60:
                main = vision.language(raw)
                lang = main + "+ara" if main != "ara" and engine.ARABIC.search(raw) else main
            alt, score = vision.read_page(
                im.convert("L"), lang, opt["mode"] in ("max", "islam", "ara"), False
            )
        if reserve_policy.prefer_ocr(raw, alt, score, force=opt["mode"] == "ocr"):
            flags.append(f"OCR {score}/100")
            return engine.reflow(alt, set())[0], True, flags
        if bad and raw:
            flags.append("сохранён цифровой текст; OCR не подтвердил улучшение")
        if illustrated:
            flags.append("сверить изображения с оригиналом")
    except ERRORS:
        flags.append("ошибка OCR")
    if raw:
        return engine.reflow(regional, set())[0], bool(recovered), flags
    # A single unreadable page must not discard the rest of the book.
    # Do not invent text or claim that this is a blank page.
    return (f"> ⚠ Страница PDF {page}: текст не извлечён. Сверить с оригиналом.",
            False, flags + ["текст не извлечён; страница требует ручной проверки"])


def process(path, opt, tick, previous, save, metrics):
    try:
        info = call("pdfinfo", path).decode(errors="replace")
        count = int(re.search(r"(?m)^Pages:\s+(\d+)", info)[1])
    except (*ERRORS, TypeError):
        raise engine.InputError(
            "Poppler не смог открыть PDF. Проверь пароль и целостность файла."
        ) from None
    idx = engine.pages(opt["spec"], count)
    if not 0 < len(idx) <= 1500:
        raise engine.InputError("Выбери от 1 до 1500 страниц.")
    try:
        rows = call(
            "pdfimages", "-f", str(idx[0] + 1), "-l", str(idx[-1] + 1), "-list", path
        ).splitlines()
        images = {
            int(r[0]) - 1
            for line in rows
            if len(r := line.split()) > 4
            and r[0].isdigit()
            and r[2] == b"image"
            and int(r[3]) >= 55
        }
    except ERRORS:
        images = set(idx)
    margins = Counter()
    if len(idx) >= 5 and opt["mode"] not in ("ocr", "fast"):
        sample = sorted({idx[round(k * (len(idx) - 1) / (min(12, len(idx)) - 1))]
                         for k in range(min(12, len(idx)))})
        for i in sample:
            try:
                margins.update(reserve_policy.margin_sample(call(
                    "pdftotext", "-f", str(i+1), "-l", str(i+1), "-bbox-layout", path, "-"
                )))
            except (*ERRORS, ParseError, KeyError):
                continue
    repeated = {key for key, n in margins.items() if n >= 3}
    def alternate(i):
        body, used, flags = read(path, i, opt, i in images)
        if not used:
            body = reserve_policy.remove_margins(body, repeated)
            if opt["mode"] not in ("ocr", "fast") and len(body) >= 120:
                try:
                    xml = call("pdftotext", "-f", str(i+1), "-l", str(i+1), "-bbox-layout", path, "-")
                    body = reserve_policy.format_headings(body, xml)
                except (*ERRORS, ParseError, KeyError):
                    pass
        return body, used, flags

    def convert(results=None):
        return list(engine.process(
            None,
            idx,
            opt,
            tick,
            previous,
            save,
            metrics,
            safe=True,
            alternate=alternate,
            results=results,
        ))

    start = len(previous["parts"]) if previous else 0
    workers = min(pipeline.worker_count(), len(idx) - start)
    if workers >= 2:
        metrics["workers"] = workers
        # Only external Poppler/Tesseract processes touch the PDF here.
        def page(n):
            reader = engine.prepare_reader(None, idx, opt, lambda *_: None, {},
                                           safe=True, alternate=alternate)
            return reader(n)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            result = convert(pipeline.ordered(pool, start, len(idx), page, window=workers * 32))
    else:
        result = convert()
    result[1] += " Poppler · сверь арабские цитаты и изображения с оригиналом."
    check_images = sorted(set(idx) & images)
    if check_images:
        numbers = ", ".join(str(i + 1) for i in check_images[:15])
        result[1] += (
            " Текст внутри изображений мог сохраниться не полностью. Стр. PDF с изображениями — "
            + numbers
            + ("…" if len(check_images) > 15 else ".")
        )
    return result
