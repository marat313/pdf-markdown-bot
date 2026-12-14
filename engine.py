import perf
import os, re, subprocess, hashlib, time
import reading
import adaptive
import reserve_policy
import arabic_quality
import pymupdf as pdf
import pymupdf4llm as md

TOKEN = os.getenv("BOT_TOKEN")
OWNER = os.getenv("OWNER_ID", "").strip()
CONVERTER_REV = b"adaptive-v3.3"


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
        or reading.noise(text) >= 5
        or re.search(r"[ﺀ-ﻼ][À-ɏ]", text)
        or re.sub(r"\[\d+(?:[:/]\d+)?\]", "", text).count("[") >= 3
        or len(re.findall(r"(?<!\S)[ء-ي](?!\S)", text)) >= 4
    )


def arabic_blocks(page, force, recognize=None):
    if recognize is None:
        recognize = FragmentCache()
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
            result = (
                recognize(page, clip, "ara+eng+rus")
                if mixed
                else reading.best_arabic(page, clip, recognize)
            )
            if not ARABIC.search(result) and box.height < 1.6 * max(1, line_height):
                result = recognize(page, clip, "ara", "13")
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError):
            result = ""
        if result:
            result = reading.recover_number(page.get_texttrace(), box, result)
        if len(re.findall(r"[ء-ي]", result)) >= 2 and not BAD.search(result):
            if not force and arabic_quality.arabic_count(value) >= 6:
                checked = reading.recover_number(page.get_texttrace(), box, value, require_reference=False)
                if arabic_quality.reference_repair(checked,result):
                    output.append("\n" + result + "\n")
                elif arabic_quality.dominant(value) and arabic_quality.numbers(checked)==arabic_quality.numbers(result):
                    output.append("\n" + arabic_quality.pack_candidate(value,result) + "\n")
                else:
                    output.append(value)
            else:
                output.append("\n" + result + "\n")
        else:
            output.append(value)
    return "\n".join(output).strip(), used


class FragmentCache:
    def __init__(self):
        self.current = None
        self.results = {}
        self.hits = 0

    def __call__(self, page, clip=None, lang=None, psm="6"):
        area = clip or page.rect
        key = (page.number, tuple(area), bool(clip))
        if self.current != key:
            scale = min((5.5 if area.height < 95 else 4) if clip else 3, 3800 / max(area.width, area.height, 1))
            pix = perf.measure("raster_s", page.get_pixmap,
                matrix=pdf.Matrix(scale, scale), colorspace=pdf.csGRAY, clip=clip
            )
            self.png = pix.tobytes("png")
            self.digest = hashlib.sha256(self.png).digest()
            self.current = key
        query = self.digest, lang, psm, bool(clip)
        if query in self.results:
            self.hits += 1
            return self.results[query]
        value = recognize(page, clip, lang, psm, self.png)
        if len(self.results) >= 512:
            self.results.pop(next(iter(self.results)))
        if len(value) < 12000:
            self.results[query] = value
        return value


def recognize(page, clip=None, lang=None, psm="6", png=None):
    if png is None:
        area = clip or page.rect
        scale = min((5.5 if area.height < 95 else 4) if clip else 3, 3800 / max(area.width, area.height, 1))
        pix = perf.measure("raster_s", page.get_pixmap,
            matrix=pdf.Matrix(scale, scale), colorspace=pdf.csGRAY, clip=clip
        )
        png = pix.tobytes("png")
    args = ["-l", lang or os.getenv("OCR_LANG", "rus+eng+ara")]
    if clip:
        args += ["--psm", psm]
    return perf.recognize(png, args, 90).decode().strip()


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
            and not re.match(r"^([#>|*+\-_]|\d+[.)]\s|<!--)", prev)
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


def preflight(doc, indices, opt, safe):
    mode = opt["mode"]
    edge_cache = {}
    repeated = Counter()
    geometric_edges = set()
    if not safe and mode not in ("fast", "ocr"):
        try:
            geometric_edges = adaptive.recurring_edges(doc, indices)
        except (RuntimeError, ValueError, TypeError):
            pass
    if not safe and mode != "fast":
        for i in indices[:40]:
            edge_cache[i] = set(edges(doc[i]))
            repeated.update(edge_cache[i])
    margins = {
        k for k, v in repeated.items() if v >= max(3, min(40, len(indices)) * 0.45)
    }
    samples = {} if safe else {i: doc[i].get_text().strip() for i in indices[:8]}
    digital_book = len(indices) > 8 and sum(map(bool, samples.values())) >= 5
    hints = Counter(vision.language(t) for t in samples.values() if len(t) > 60)
    hint = next((lang for lang, n in hints.most_common(1) if n >= 4), None)

    return edge_cache, margins, geometric_edges, samples, digital_book, hint


def prepare_reader(doc, indices, opt, tick, stats, safe=False, alternate=None, prepared=None):
    """Own all PDF objects and OCR caches inside one process."""
    fragments = FragmentCache()
    perf.begin()

    mode = opt["mode"]
    deep = mode in ("max", "islam")
    lang = opt["lang"]
    headers = False if safe else None
    edge_cache, margins, geometric_edges, samples, digital_book, hint = (
        prepared if prepared is not None else preflight(doc, indices, opt, safe)
    )

    def read(n):
        nonlocal headers
        baseline = perf.counters()
        i = indices[n]
        scans = joins = removed = 0
        sources = []
        before = fragments.hits
        started = time.monotonic()
        if safe:
            stats["step"] = f"Резервное чтение · стр. {i + 1}"
            tick(n, len(indices))
        if alternate is not None:
            body, used, flags = alternate(i)
            if used:
                sources.append(i)
                scans += 1
        else:
            page = doc[i]
            fragments.current = None
            raw = samples[i] if i in samples else perf.measure("extract_s", page.get_text).strip()
            stats["step"] = "OCR" if mode == "ocr" or not raw else "Текст и вёрстка"
            tick(n, len(indices))
            body = raw
            flags = []
            layout = None
            if raw and mode not in ("ocr", "fast", "ara"):
                try:
                    layout = adaptive.render(page, geometric_edges, suspect)
                except (RuntimeError, ValueError, TypeError, KeyError):
                    flags.append("анализ вёрстки недоступен")
            if raw and mode != "ocr" and not layout:
                layout = reading.reconstruct(page, fragments, flags, mode == "ara")
            if layout:
                body = clean_text(layout)
                if flags:
                    sources.append(i)
                    scans += 1
            if raw and mode != "ocr" and not layout and not safe:
                try:
                    if headers is None:
                        try:
                            headers = md.IdentifyHeaders(doc, pages=indices[:24])
                        except Exception:
                            headers = False
                    body = (
                        md.to_markdown(
                            doc, pages=[i], hdr_info=headers, show_progress=False
                        ).strip()
                        or raw
                    )
                except Exception:
                    flags.append("упрощённый текст")
            # Formatting can lose a separate verse number or its enclosing marker.
            # Prefer the source layer when this happens on a legible Arabic page.
            if (
                raw
                and not layout
                and mode != "ocr"
                and ARABIC.search(raw)
                and not BAD.search(raw)
            ):
                marks = r"\d+|[۝﴿﴾]"
                if Counter(re.findall(marks, raw)) - Counter(re.findall(marks, body)):
                    body = raw
            used = bool(layout)
            if (
                not layout
                and mode not in ("ocr", "fast")
                and (ARABIC.search(raw) or len(BAD.findall(raw)) >= 2)
            ):
                if mode == "ara" or suspect(raw) or suspect(body):
                    try:
                        rebuilt, used = arabic_blocks(
                            page, mode == "ara" or not suspect(raw), fragments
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
                    if local == "auto" and hint and hint not in ("eng", "rus", "ara"):
                        local = hint + "+rus+eng+ara"
                    stats["step"] = "OCR · " + local
                    tick(n, len(indices))
                    alt, confidence = vision.ocr(
                        page,
                        local,
                        deep or (mode == "ai" and lang == "ara"),
                        cache=fragments,
                    )
                    if (
                        digital_book
                        and not raw
                        and mode != "ocr"
                        and confidence < (80 if i == 0 or i >= len(doc) - 4 else 65)
                    ):
                        flags.append("пропущено изображение с низкой оценкой OCR")
                    elif (
                        alt
                        and raw
                        and mode != "ocr"
                        and not reserve_policy.prefer_ocr(raw, alt, confidence)
                    ):
                        flags.append("сохранён исходный текст · сверить OCR")
                    elif alt:
                        body = alt
                        scans += 1
                        if confidence < 75:
                            flags.append(f"низкая оценка OCR {confidence}/100")
                        if ARABIC.search(body):
                            if i not in sources:
                                sources.append(i)
                            flags.append("арабский OCR · сверить")
                    else:
                        flags.append("OCR без результата")
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                    flags.append("ошибка OCR")
            if mode != "fast" and not layout:
                edge = edge_cache[i] if i in edge_cache else set(edges(page))
                drop = edge & margins
                drop.update(x for x in edge if x == str(i + 1))
                if ARABIC.search(body):
                    drop = {x for x in drop if not re.search(r"\d|[۝﴿﴾]", x)}
                old = body
                body, count = reflow(body, drop, indent_starts(page) if raw else ())
                if not body:
                    body = old
                else:
                    removed += sum(x.strip("*# ") in drop for x in old.splitlines())
                joins += count

        if alternate is None and (n + 1) % 20 == 0:
            pdf.TOOLS.store_shrink(80)
        return (
            i,
            body,
            flags,
            scans,
            joins,
            removed,
            sources,
            fragments.hits - before,
            time.monotonic() - started,
            dict(perf.counters() - baseline),
        )

    return read


def process(
    doc,
    indices,
    opt,
    tick,
    resume=None,
    save=None,
    metrics=None,
    *,
    safe=False,
    alternate=None,
    results=None,
):
    started = time.monotonic()
    stats = metrics if metrics is not None else {}
    mode = opt["mode"]
    scans = joins = removed = 0
    if results is None:
        read = prepare_reader(doc, indices, opt, tick, stats, safe, alternate)
    notes = []
    refs = []
    parts = []
    sources = []
    issues = []
    if resume and [p[0] for p in resume["parts"]] == indices[: len(resume["parts"])]:
        parts, sources, issues, notes, refs, scans, joins, removed = (
            resume[k]
            for k in (
                "parts",
                "sources",
                "issues",
                "notes",
                "refs",
                "scans",
                "joins",
                "removed",
            )
        )
    stats.update(
        start=len(parts),
        prep=round(stats.get("preflight_s", 0) + time.monotonic() - started, 2),
        ocr=scans,
        issues=len(issues),
        hits=0,
        ocr_time=0,
    )
    if results is None:
        results = map(read, range(len(parts), len(indices)))
    else:
        workers = stats.get("workers", 1)
        stats["step"] = (("Резерв · 2 процесса" if safe else "Два процесса") if workers == 2
                         else f"{'Резерв · ' if safe else ''}{workers} проц.")
        tick(len(parts), len(indices))
    stats["page_work_seconds"] = 0.0
    for n, row in enumerate(results, start=len(parts)):
        i, body, flags, num, joined, dropped, src, hits, elapsed, *extra = row
        if extra:
            for field, value in extra[0].items():
                stats[field] = stats.get(field, 0) + value
            if extra[0].get("tesseract_s", 0) > stats.get("slowest_ocr_s", 0):
                stats.update(slowest_ocr_s=extra[0]["tesseract_s"], slowest_page=i+1)
        if indices[n] != i:
            raise InputError("Нарушена последовательность страниц.")
        scans += num
        joins += joined
        removed += dropped
        sources.extend(src)
        if mode == "ai" and ARABIC.search(body) and reading.noise(body) > 0:
            flags.append("арабский фрагмент требует проверки")
        flags += problems(body)
        if flags:
            issues.append(i)
            notes.append(f"{i + 1} · " + ", ".join(flags))
        if mode == "islam":
            for result in checkrefs.check(body):
                if "недоступна" in result and refs:
                    continue
                refs.append(f"{i + 1} · {result}")
        parts.append((i, body))
        stats["page_work_seconds"] += elapsed
        if num:
            stats["ocr_time"] += elapsed
        stats.update(ocr=scans, issues=len(issues), hits=stats["hits"] + hits)
        if save and ((n + 1) % 10 == 0 or n + 1 == len(indices) or (safe and n < 10) or (extra and extra[0].get("rescued"))):
            save(
                dict(
                    parts=parts,
                    sources=sources,
                    issues=issues,
                    notes=notes,
                    refs=refs,
                    scans=scans,
                    joins=joins,
                    removed=removed,
                )
            )
        tick(n + 1, len(indices))
    if len(parts) != len(indices):
        raise InputError("Неполный результат обработки PDF.")
    unreadable = [i + 1 for i, body in parts if body.startswith("> ⚠ Страница PDF ")]
    if unreadable and not any(body.strip() and not body.startswith("> ⚠ Страница PDF ") for _, body in parts):
        raise InputError("Не удалось извлечь текст ни с одной страницы PDF.")
    stats = f"Страниц — {len(parts)} · OCR — {scans} · слов — {sum(len(s.split()) for _, s in parts)} · проверить — {len(issues)}."
    if unreadable:
        stats += f" ⚠ Без извлечённого текста — {len(unreadable)} стр.: " + ", ".join(map(str, unreadable[:20])) + ("…" if len(unreadable) > 20 else "") + "."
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


def assemble(parts, provenance=False):
    if provenance and any(body.strip() for _, body in parts):
        return "\n\n".join(f"<!-- PdfScan source page: {i + 1} -->\n\n{body.strip()}" for i, body in parts) + "\n"
    previous = -2
    blocks = []
    for i, body in parts:
        body = body.strip()
        if not body:
            continue
        if (
            blocks
            and i == previous + 1
            and re.match(r"[а-яёқғўҳa-z]", body)
            and not blocks[-1].split("\n")[-1].startswith("#")
            and re.search(r"[a-zа-яёқғўҳ,;-]$", blocks[-1])
        ):
            blocks[-1] = reading.join(blocks[-1], body)
        else:
            blocks.append(body)
        previous = i
    return "\n\n".join(blocks) + "\n"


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
