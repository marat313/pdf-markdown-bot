"""Conservative layout recovery for mixed-script, single-column books."""

import re, subprocess, unicodedata
import glyphs
import arabic_quality
import pymupdf as pdf


def space(s):
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"ﷺ\s+(нинг|дан|га|ни|лар)\b", r"ﷺ\1", s)
    return re.sub(r"ﷺ(?=[а-яёқғўҳ])(?!(?:нинг|дан|га|ни|лар)\b)", "ﷺ ", s)


def join(a, b):
    if a.endswith("\xad"):
        return a[:-1] + b
    return (
        a + ("" if a.endswith(("-", "(", "«")) or b.startswith((")", "»")) else " ") + b
    )


def noise(text):
    if not text.strip():
        return 100
    return (
        5 * sum(arabic_quality.corrupt(line) for line in text.splitlines())
        + 5
        * len(
            re.findall(
                r"[�□\ue000-\uf8ff©]|\[[\u064b-\u065f\u0670\u06d6-\u06ed ]+\]", text
            )
        )
        + 3 * len(re.findall(r"(?:^|\s)[\u064b-\u0652]", text))
        + len(re.findall(r"(?<!\S)[ء-ي](?!\S)", text)) // 3
        + len(re.findall(r"[\u064b-\u0650]{2}", text))
        + (4 * len(re.findall(r"(?<=[ء-ي])[0-9]+|[0-9]+(?=[ء-ي])", text))
           + 2 * len(re.findall(r"(?<!\d)[0-9]{3,}(?!\d)", text))
           if len(re.findall(r"[ء-ي]", text)) >= 8 else 0)
    )


def best_arabic(page, clip, recognize):
    candidates = []
    for psm in ("6", "13" if clip.height < clip.width * 0.35 else "4", "11"):
        try:
            s = recognize(page, clip, "ara", psm)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            continue
        count = len(re.findall("[ء-ي]", s))
        if count < 2:
            continue
        score = noise(s) + len(re.findall("[A-Za-zА-Яа-я]", s))
        candidates.append((count - 5 * score, s))
        if not score and count >= 6 and not re.search(r"[0-9]{3,}", s):
            break
    return max(candidates, default=(0, ""), key=lambda pair: pair[0])[1]


def logical_arabic(trace, box):
    # Naskh PDFs can store letters in logical order while layout text reverses
    # digits and separates vowel marks. Require corroborating glyph positions.
    chars = []
    xs = []
    for run in trace:
        for code, gid, (x, y), bounds in run["chars"]:
            if not (box.x0 - 1 <= x <= box.x1 + 1 and box.y0 <= y <= box.y1):
                continue
            c = chr(code)
            if c.isalpha():
                if not run["font"].startswith("NotoNaskhArabic") or not "ﹰ" <= c <= "ﻼ":
                    return None
                xs.append(x)
            if (
                c.isdecimal()
                and chars
                and chars[-1][0].isdecimal()
                and x < chars[-1][1]
            ):
                return None
            chars.append((c, x))
    if len(xs) < 3 or any(right > left + 1 for left, right in zip(xs, xs[1:])):
        return None
    return "".join(
        unicodedata.normalize("NFKC", c) if "ﹰ" <= c <= "ﻼ" else c for c, _ in chars
    )


def reconstruct(page, recognize, warnings, force=False):
    lines = []
    flags = pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES
    known = False
    trace = None
    for b in page.get_text("dict", flags=flags)["blocks"]:
        for line in b.get("lines", []):
            spans = line["spans"]
            if not spans:
                continue
            s = space("".join(x["text"] for x in spans))
            if not s:
                continue
            lead = max(spans, key=lambda x: len(x["text"]))
            font = lead["font"]
            box = pdf.Rect(line["bbox"])
            y = lead["origin"][1]
            size = lead["size"]
            if font == "Metro" and (
                y < page.rect.height * 0.08 or y > page.rect.height * 0.92
            ):
                continue
            if "LitBook" in font:
                known = True
            arabic = len(re.findall(r"[\u0600-\u06ff\ufe70-\ufefc]", s))
            broken = len(re.findall(r"[\ufffd-\uffff\ue000-\uf8ff]", s))
            if (
                arabic
                and re.search(r"[٠-٩۰-۹]{2,}", s)
                and re.search(r"[ً-ْ]", s)
                and not re.search(r"[()\[\]]", s)
                and any(run["font"].startswith("NotoNaskhArabic") for run in spans)
                and re.search("[\ufe70-\ufefc]", s)
            ):
                if trace is None:
                    trace = page.get_texttrace()
                restored = logical_arabic(trace, box)
                if restored:
                    if "�" in restored or "\x00" in restored:
                        warnings.append("неизвестный знак арабского шрифта · сверить")
                        restored = re.sub("[�\x00]+", "[…]", restored)
                    lines.append((y, "logical", box, space(restored), size))
                    continue
            special = (
                font.startswith(("SchNew", "Scheherazade"))
                and size >= 14
                and (font in glyphs.FONTS or broken or force)
            )
            damaged_arabic = arabic_quality.dominant(s) and arabic_quality.corrupt(s)
            image = (
                damaged_arabic or special
                or not re.search("[А-Яа-яЁёҲҳЎўҒғҚқ]{2}", s)
                and (special or (arabic and (broken or force)) or broken > 3)
            )
            kind = (
                "image"
                if image
                else "head"
                if font.startswith("BricCond") or (size >= 18 and not arabic)
                else "text"
            )
            if (
                kind == "text"
                and font.startswith("NotoSansArabic")
                and re.search("[\ufe70-\ufefc]", s)
            ):
                # Small inline runs may be emitted separately after the entire page.
                cells = [
                    (u, g, x)
                    for span in page.get_texttrace()
                    if span["font"] == font
                    for u, g, (x, cy), _ in span["chars"]
                    if box.x0 - 2 <= x <= box.x1 + 2
                    and box.y0 <= cy <= box.y1
                    and g >= 0
                ]
                if cells and cells[0][2] < cells[-1][2]:
                    s = unicodedata.normalize(
                        "NFKC", "".join(chr(c[0]) for c in reversed(cells))
                    )
            lines.append((y, kind, box, s, size))
    # An image can be a quotation between selectable paragraphs.
    if lines:
        for info in page.get_image_info():
            box = pdf.Rect(info["bbox"])
            if (
                box.width < 55
                or box.height < 9
                or box.get_area() > page.rect.get_area() * 0.65
            ):
                continue
            if any(
                (box & item[2]).get_area() > item[2].get_area() * 0.4 for item in lines
            ):
                continue
            lines.append(((box.y0 + box.y1) / 2, "raster", box, "", 12))
    if known:
        for index, (y, k, box, s, size) in enumerate(lines):
            if (
                k == "text"
                and re.search(r"[\u0600-\u06ff]", s)
                and not re.search("[а-яА-Я]", s)
                and size >= 14
                and (force or re.search("[�\ue000-\uf8ff]", s))
            ):
                lines[index] = (y, "image", box, s, size)
    if not lines or not (
        known or any(x[1] in ("image", "raster", "logical") for x in lines)
    ):
        return None
    groups = []
    for y, k, box, s, size in sorted(lines, key=lambda l: (round(l[0]), l[2].x0)):
        if (
            groups
            and groups[-1][0] == k
            and k not in ("raster", "logical")
            and not (
                k == "text"
                and known
                and box.x0 > groups[-1][1].x0 + 12
                and re.search(r"[.!?»:…]$", groups[-1][3])
                and s[:1].isupper()
            )
            and (k != "image" or (y - groups[-1][2] >= .30 * size
                 and min(box.x1,groups[-1][1].x1)-max(box.x0,groups[-1][1].x0)
                     >= .25*min(box.width,groups[-1][1].width)))
            and y - groups[-1][2] <= size * (1.35 if k == "image" else 1.94)
        ):
            g = groups[-1]
            g[1] |= box
            g[2] = y
            g[3] = join(g[3], s)
        else:
            groups.append([k, box, y, s])
    result = []
    trace = None
    for k, box, y, s in groups:
        if k in ("image", "raster"):
            if k == "image":
                if trace is None:
                    trace = page.get_texttrace()
                value = glyphs.decode(trace, box)
                if value and (not arabic_quality.corrupt(s) or arabic_quality.suitable(s, value)):
                    result.append(space(value))
                    continue
            clip = (box * page.rotation_matrix + (-3, -2, 3, 2)) & page.rect
            value = ""
            if not clip.is_empty:
                value = best_arabic(page, clip, recognize)
            if k == "image" and value:
                value = recover_number(trace, box, value)
            letters = len(re.findall("[ء-ي]", value))
            if k == "image" and arabic_quality.dominant(s) and arabic_quality.corrupt(s):
                # PDF presentation-form strings may carry visual-order digits.
                # Compare against a number independently recovered from glyph coordinates.
                checked_source = recover_number(trace, box, s, require_reference=False)
                if arabic_quality.suitable(checked_source, value):
                    if arabic_quality.reference_repair(checked_source, value):
                        result.append(space(value))
                    elif arabic_quality.literal_glyph_repair(s, value):
                        result.append(space(value))
                        warnings.append("восстановлены неизвестные глифы без изменения читаемых букв · сверить")
                    else:
                        result.append(arabic_quality.pack_candidate(s, space(value)))
                    warnings.append("локальный OCR повреждённой арабской кодировки · сверить")
                else:
                    result.append(s)
                    warnings.append("арабская кодировка повреждена; исходный фрагмент сохранён")
                continue
            if (
                letters >= 3
                and letters
                >= 0.7
                * len(
                    re.sub(
                        r"[\s\u064b-\u065f]|۝\s*\d{1,3}|[﴿﴾(]\d{1,3}[﴿﴾)]", "", value
                    )
                )
                and not re.search("[�a-zA-Zа-яА-Я]", value)
                and (k != "raster" or (letters >= 6 and noise(value) < 5))
            ):
                if k == "image" and arabic_quality.arabic_count(s) >= 6:
                    checked_source = recover_number(trace, box, s, require_reference=False)
                    if arabic_quality.reference_repair(checked_source,value):
                        result.append(space(value))
                    elif arabic_quality.numbers(checked_source) == arabic_quality.numbers(value):
                        result.append(arabic_quality.pack_candidate(s,space(value)))
                    else:
                        result.append(s)
                else:
                    result.append(space(value))
                warnings.append("арабский OCR · сверить")
            else:
                warnings.append("фрагмент без уверенного распознавания")
                if k == "image" and s.strip():
                    result.append(s)
                elif k == "raster":
                    other = ""
                    try:
                        if not clip.is_empty:
                            other = recognize(page, clip, "rus+eng+uzb+ara", "6")
                    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                        pass
                    if len(re.findall(r"[^\W\d_]", other)) >= 8 and len(other.split()) >= 2 and noise(other) < 5:
                        result.append(space(other))
                        warnings.append("OCR изображения · сверить")
                    else:
                        result.append(f"> Изображение на стр. PDF {page.number + 1}: текст не распознан уверенно. Сверить с оригиналом.")
        elif k == "head":
            result.append("## " + s)
        else:
            result.append(s)
    return "\n\n".join(result)


def recover_number(trace, box, value, require_reference=True):
    """Prefer a unique, spatially ordered source number to a damaged OCR token."""
    if require_reference and not re.search(r"سورة|الآية|آية|آیه|[۝﴿﴾:]", value):
        return value
    cells = []
    for span in trace:
        for u, g, (x, y), bounds in span["chars"]:
            if (
                g >= 0
                and chr(u).isdecimal()
                and box.x0 - 1 <= x <= box.x1 + 1
                and box.y0 <= y <= box.y1
            ):
                cells.append((x, y, bounds[2], chr(u)))
    if not 1 <= len(cells) <= 3:
        return value
    cells.sort()
    for prev, nxt in zip(cells, cells[1:]):
        if abs(prev[1] - nxt[1]) > 1 or abs(prev[2] - nxt[0]) > 1.2:
            return value
    number = "".join(cell[-1] for cell in cells)
    tokens = list(re.finditer(r"[\d؟?]+", value))
    if (
        len(tokens) != 1
        or len(tokens[0][0]) != len(number)
        or not any(c.isdecimal() for c in tokens[0][0])
    ):
        return value
    m = tokens[0]
    return value[: m.start()] + number + value[m.end() :]
