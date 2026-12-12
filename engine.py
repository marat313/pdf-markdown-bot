import os, re, time, subprocess
import reading
import pymupdf as pdf
import pymupdf4llm as md

TOKEN = os.getenv("BOT_TOKEN")
OWNER = os.getenv("OWNER_ID", "").strip()
LIMIT = 19_000_000


class InputError(Exception):
    pass


def clean_text(text):
    # Repair UTF-8 punctuation previously decoded as Windows-1251/1252.
    for char in "‘’“”«»ʻʼ–—…№":
        for codec in ("cp1251", "cp1252", "latin1"):
            bad = char.encode().decode(codec, errors="replace")
            if bad in text:
                text = text.replace(bad, char)
    text = re.sub(r"(?<=[oOgG])вЂ[□\x98]", "‘", text)

    # Only reverse longer runs of corrupted Cyrillic if conversion is lossless.
    def restore(match):
        raw = match.group()
        try:
            fixed = raw.encode("cp1251").decode("utf-8")
        except UnicodeError:
            return raw
        return (
            fixed if re.fullmatch(r"[А-Яа-яЁёЎўҚқҒғҲҳ\u0600-\u06ff]+", fixed) else raw
        )

    return re.sub(r"(?:[РСТУШЩ][^\x00-\x7f]){2,}", restore, text)


def markdown_bytes(text):
    # A BOM lets viewers distinguish UTF-8 from legacy Cyrillic encodings.
    return clean_text(text).encode("utf-8-sig")


def repair_markdown(data):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise InputError("Нужен исходный .md в UTF-8 или PDF.") from None
    return markdown_bytes(text)


ARABIC = re.compile(
    r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufefc]"
)
BAD = re.compile(r"[\ufffd-\uffff\ue000-\uf8ff□]")
OTHER = re.compile(r"[A-Za-zА-Яа-яЁё]")


def suspect(text):
    return bool(
        BAD.search(text)
        or re.search(r"[ﺀ-ﻼ][À-ɏ]", text)
        or text.count("[") >= 3
        or len(re.findall(r"(?<!\S)[ء-ي](?!\S)", text)) >= 4
    )


def arabic_blocks(page, force):
    # Keep neighbouring translation lines digital, even in a shared PDF block.
    groups = []
    flags = pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES
    for block in page.get_text("dict", flags=flags, sort=True)["blocks"]:
        for line in block.get("lines", []):
            value = "".join(s["text"] for s in line["spans"]).strip()
            if not value:
                continue
            box = pdf.Rect(line["bbox"])
            ar = len(ARABIC.findall(value))
            bad = len(BAD.findall(value))
            target = (
                bool(ar or bad)
                and not re.fullmatch(r"[\sﷺﷻﷲ]*", value)
                and not (len(OTHER.findall(value)) > 3 and ar <= 2 and not bad)
            )
            if target and groups and groups[-1][0]:
                last = groups[-1][1]
                if box.y0 <= last.y1 + max(12, box.height) and box.y1 >= last.y0 - 4:
                    groups[-1][1] |= box
                    groups[-1][2].append(value)
                    continue
            groups.append([target, box, [value], box.height])

    output = []
    used = False
    for target, box, lines, line_height in groups:
        value = "\n".join(lines)
        if not target:
            output.append(value)
            continue
        if not force and not suspect(value):
            output.append("\n" + value + "\n")
            continue
        used = True
        clip = (box * page.rotation_matrix + (-5, -4, 5, 4)) & page.rect
        mixed = len(OTHER.findall(value)) > 3
        try:
            result = recognize(page, clip, "ara+eng+rus" if mixed else "ara")
            if not ARABIC.search(result) and box.height < 1.6 * max(1, line_height):
                result = recognize(page, clip, "ara", "13")
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError):
            result = ""
        ref = f"стр. PDF {page.number + 1}"
        if len(re.findall(r"[ء-ي]", result)) >= 2 and not BAD.search(result):
            output.append(
                f"\n_Арабский текст · OCR, сверьте с оригиналом ({ref})._\n\n{result}\n"
            )
        else:
            output.append(f"\n_Не удалось надёжно распознать фрагмент ({ref})._\n")
            if mixed or not suspect(value):
                output.append(value)
    return "\n".join(output).strip(), used


def recognize(page, clip=None, lang=None, psm="6"):
    area = clip or page.rect
    scale = min(4 if clip else 3, 3800 / max(area.width, area.height, 1))
    pix = page.get_pixmap(
        matrix=pdf.Matrix(scale, scale), colorspace=pdf.csGRAY, clip=clip
    )
    result = subprocess.run(
        [
            "tesseract",
            "stdin",
            "stdout",
            "-l",
            lang or os.getenv("OCR_LANG", "rus+eng+ara"),
        ]
        + (["--psm", psm] if clip else []),
        input=pix.tobytes("png"),
        capture_output=True,
        check=True,
        timeout=90,
    )
    return result.stdout.decode().strip()


from collections import Counter
import vision, checkrefs, formats


def pages(spec, count):
    if not spec:
        return list(range(count))
    nums = set()
    for part in spec.split(","):
        m = re.fullmatch(r"(\d{1,5})(?:[-–](\d{0,5}))?", part.strip())
        if not m:
            raise InputError("Укажи диапазон как 1,13,50-55 или 101-")
        a = int(m[1])
        b = a if m[2] is None else int(m[2] or count)
        if not 1 <= a <= b <= count:
            raise InputError(f"В файле {count} стр. Проверь диапазон.")
        nums.update(range(a - 1, b))
    return sorted(nums)


def edges(page):
    h = page.cropbox.height
    for b in page.get_text("blocks"):
        if b[6] == 0 and (b[3] < 0.1 * h or b[1] > 0.9 * h):
            for line in b[4].splitlines():
                line = line.strip()
                if 0 < len(line) < 95:
                    yield line


def indent_starts(page):
    # Use left edges only on clearly single-column Latin/Cyrillic text.
    rows = []
    for b in page.get_text(
        "dict", flags=pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES
    )["blocks"]:
        for line in b.get("lines", []):
            s = "".join(span["text"] for span in line["spans"]).strip()
            if len(s) > 20 and not ARABIC.search(s):
                rows.append((round(line["bbox"][0]), s[:20]))
    if len(rows) < 5:
        return set()
    left, count = Counter(x for x, _ in rows).most_common(1)[0]
    if count < len(rows) * 0.45:
        return set()
    return {start for x, start in rows if 7 <= x - left <= 45}


def reflow(body, remove, starts=()):
    lines = []
    joined = 0
    fenced = False
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("~~~") or s.startswith(chr(96) * 3):
            fenced = not fenced
        if fenced or line.startswith("    "):
            lines.append(line)
            continue
        if s.strip("*# ") in remove:
            continue
        prev = lines[-1] if lines else ""
        if prev and s[:20] in starts:
            lines.append("")
            prev = ""
        if (
            s
            and prev
            and not re.match(r"^([#>|*+\-_]|\d+[.)]\s)", s)
            and not re.match(r"^([#>|*+\-_]|\d+[.)]\s)", prev)
            and not ARABIC.search(s + prev[-50:])
            and s[0].islower()
        ):
            if prev.endswith("\xad"):
                lines[-1] = prev[:-1] + s
                joined += 1
                continue
            if len(prev) > 22 and prev[-1] not in '.!?…:;»"':
                lines[-1] = prev + ("" if prev.endswith("-") else " ") + s
                joined += 1
                continue
        lines.append(s)
    return "\n".join(lines).strip(), joined


def problems(body):
    flags = []
    if BAD.search(body):
        flags.append("испорченные символы")
    if re.search(r"[a-zA-Z][а-яА-Я]|[а-яА-Я][a-zA-Z]", body):
        flags.append("смешение алфавитов")
    if re.search(r"(?:\b\w\s+){6}", body):
        flags.append("разрыв букв")
    if re.search(r"(?m)^(.{20,})\n\1$", body):
        flags.append("повтор строки")
    if len(body) < 25:
        flags.append("мало текста")
    return flags


def process(doc, indices, opt, tick, checkpoint, assets=None):
    if assets is None:
        assets = {}
    mode = opt["mode"]
    deep = mode in ("max", "islam")
    lang = opt["lang"]
    notes = []
    refs = []
    parts = []
    sources = []
    issues = []
    repeated = Counter()
    if mode != "fast":
        for i in indices[:40]:
            repeated.update(set(edges(doc[i])))
    margins = {
        k for k, v in repeated.items() if v >= max(3, min(40, len(indices)) * 0.45)
    }
    try:
        headers = md.IdentifyHeaders(doc, pages=indices[:24])
    except Exception:
        headers = False
    scans = joins = removed = 0
    started = time.monotonic()
    for n, i in enumerate(indices):
        tick(n, len(indices))
        page = doc[i]
        raw = page.get_text().strip()
        body = raw
        flags = []
        layout = None
        if raw and mode not in ("ocr", "fast"):
            layout = reading.reconstruct(page, i + 1, assets, mode == "ara")
        if layout:
            body = layout
            if "![Арабский фрагмент" in body or "〔PDF" in body:
                sources.append(i)
                flags.append("цитата по изображению оригинала")
        if raw and mode != "ocr" and not layout:
            try:
                body = (
                    md.to_markdown(
                        doc, pages=[i], hdr_info=headers, show_progress=False
                    ).strip()
                    or raw
                )
            except Exception:
                flags.append("упрощённый текст")
        used = bool(layout)
        if (
            not layout
            and mode not in ("ocr", "fast")
            and (ARABIC.search(raw) or len(BAD.findall(raw)) >= 2)
        ):
            if mode == "ara" or suspect(raw) or suspect(body):
                try:
                    rebuilt, used = arabic_blocks(
                        page, mode == "ara" or not suspect(raw)
                    )
                    if used:
                        body = rebuilt
                        flags.append("арабский фрагмент · сверить")
                        sources.append(i)
                        scans += 1
                except (RuntimeError, ValueError):
                    sources.append(i)
                    flags.append("ошибка арабской вставки")
        if not used and (
            mode == "ocr"
            or not body
            or (len(raw) < 30 and page.get_images())
            or (deep and len(BAD.findall(body)) > 3)
        ):
            try:
                local = lang
                if mode == "ara":
                    local = "ara"
                if lang == "auto" and len(raw) > 60 and mode != "ara":
                    local = vision.language(raw)
                alt, confidence = vision.ocr(page, local, deep)
                if alt:
                    body = alt
                    scans += 1
                    if confidence < 75:
                        flags.append(f"низкая оценка OCR {confidence}/100")
                    if ARABIC.search(body):
                        if i not in sources:
                            sources.append(i)
                        flags.append("арабский OCR · сверить")
                        body = (
                            f"_OCR · сверьте с оригиналом, стр. PDF {i + 1}._\n\n"
                            + body
                        )
                else:
                    flags.append("OCR без результата")
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                flags.append("ошибка OCR")
        if (
            not raw
            and mode == "islam"
            and ("OCR" in " ".join(flags) or ARABIC.search(body))
        ):
            label = f"p{i + 1}-0"
            if i not in sources:
                sources.append(i)
            if sum(map(len, assets.values())) < 14000000:
                scale = min(2, 1700 / max(page.rect.height, page.rect.width, 1))
                assets[label] = page.get_pixmap(
                    matrix=pdf.Matrix(scale, scale)
                ).tobytes("jpeg", jpg_quality=80)
                body = f"![Страница {i + 1}][{label}]"
            else:
                body = f"〔PDF · {i + 1}〕"
        if mode != "fast" and not layout:
            drop = set(edges(page)) & margins
            drop.update(x for x in edges(page) if x == str(i + 1))
            old = body
            body, count = reflow(body, drop, indent_starts(page) if raw else ())
            if not body:
                body = old
            else:
                removed += sum(x.strip("*# ") in drop for x in old.splitlines())
            joins += count
        flags += problems(body)
        if flags:
            issues.append(i)
            notes.append(f"{i + 1} · " + ", ".join(flags))
        if mode == "islam":
            for result in checkrefs.check(body):
                if "недоступна" in result and refs:
                    continue
                refs.append(f"{i + 1} · {result}")
        parts.append((i, body or "_Текст не извлечён._"))
        tick(n + 1, len(indices))
        if n + 1 < len(indices) and (
            opt["op"] == "batch"
            and (n + 1) % opt["size"] == 0
            or time.monotonic() - started > 420
        ):
            checkpoint(parts)
            started = time.monotonic()
        if (n + 1) % 20 == 0:
            pdf.TOOLS.store_shrink(80)
    stats = f"Страниц — {len(parts)} · OCR — {scans} · слов — {sum(len(s.split()) for _, s in parts)} · проверить — {len(issues)}."
    report = [
        stats,
        f"Соединено строк — {joins}. Убрано строк на полях — {removed}.",
        "Оценка OCR не равна точности. Числа слева — страницы исходного PDF.",
        *notes,
    ]
    if mode == "islam":
        report += [
            "",
            "Возможные ссылки · Tanzil Project https://tanzil.net/",
            "Сравнение букв без огласовок с ближайшим фрагментом. Ссылки и совпадения требуют проверки. Текст не исправлялся.",
            *(refs or ["Поддерживаемые ссылки не обнаружены."]),
        ]
    return parts, stats, "\n".join(report), sources, issues


def assemble(parts):
    previous = -2
    toc = []
    blocks = []
    for i, body in parts:
        for h in re.findall(r"(?m)^#{1,3} (.{2,240})$", body):
            toc.append(f"- {h} · PDF {i + 1}")
        if (
            blocks
            and len(blocks[-1]) > 60
            and re.match(r"^[а-яёa-z]", body)
            and re.search(r"[a-zа-яё]{3}$", blocks[-1])
            and i == previous + 1
        ):
            blocks[-1] += f" <!-- page {i + 1} --> " + body
        else:
            blocks.append(f"<!-- page {i + 1} -->\n\n{body}")
        previous = i
    prefix = (
        "## Оглавление\n\n" + "\n".join(toc) + "\n\n" if 2 <= len(toc) <= 300 else ""
    )
    return prefix + "\n\n---\n\n".join(blocks) + "\n"


def chunks(text, op, size):
    if op == "chapters":
        parts = re.split(r"(?m)(?=^#{1,3} )", text)
    else:
        parts = []
        while len(text) > size:
            cut = text.rfind("\n", size // 2, size)
            if cut < 0:
                cut = size
            parts.append(text[:cut])
            text = text[cut:]
        parts.append(text)
    return formats.archive(
        (f"{n:03}.md", markdown_bytes(x)) for n, x in enumerate(parts, 1) if x.strip()
    )


def footnotes(text):
    return (
        "\n\n".join(
            re.findall(r"(?m)^(?:\[\^?\d+\]:?|\d{1,3}[.)]|[¹²³⁴⁵⁶⁷⁸⁹])\s+.+$", text)
        )
        or "Явных меток сносок не найдено."
    )
