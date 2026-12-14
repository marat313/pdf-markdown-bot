"""One Markdown book with a clearly separated, source-attributed verification appendix."""

from collections import Counter
import re
from difflib import SequenceMatcher
import unicodedata as ud
from pathlib import Path
from xml.etree.ElementTree import ParseError
import checkrefs
import reading
import hadith_refs
import quran_verify
import citations
import arabic_quality

REF = re.compile(
    r"(?<![!\w])[\[(](\d{1,3}):(\d{1,3})(?:[-–—](\d{1,3}))?[\])](?!\()|(?:Коран|Qur[’']?an|قرآن)\s+(\d{1,3}):(\d{1,3})(?:[-–—](\d{1,3}))?",
    re.I,
)
CYR = re.compile("[А-Яа-яЁёҲҳЎўҒғҚқ]")
AR = re.compile("[ء-غف-ي]")
LAT = re.compile("[A-Za-zÀ-ɏ]")
MIX = str.maketrans("aAceEoOpPxXyKMTBH", "аАсеЕоОрРхХуКМТВН")
MARKER = "<!-- PdfScan:verification-v1 -->"


def fix_word(m):
    word = m[0]
    if word in ("Бy", "Uлар"):
        return {"Бy": "Бу", "Uлар": "Улар"}[word]
    if len(CYR.findall(word)) >= 2 or (
        len(word) >= 3 and CYR.search(word) and not re.search("[A-Za-z]{2}", word)
    ):
        fixed = word.translate(MIX)
        if not re.search("[a-zA-Z]", fixed):
            return fixed
    return word


def cleanup(text, variants=None):
    # Repair an old false positive only in a commentary heading followed by a list.
    text = re.sub(r"(?im)^(Шарҳ[ \t]*:[ \t]*\n[ \t]*1) \[94:1\](?=\.)", r"\1", text)
    out = []
    fence = False
    for raw in text.splitlines():
        if raw.lstrip().startswith(("~~~", chr(96) * 3)):
            fence = not fence
            out.append(raw)
            continue
        if fence or raw.startswith("    ") or "|" in raw or "://" in raw:
            out.append(raw)
            continue
        s = raw.strip()
        if re.fullmatch(r"\**_{10,}\**", s):
            continue
        if not s:
            if out and out[-1]:
                out.append("")
            continue
        s = re.sub(r"\b[^\W\d_]+\b", fix_word, s)
        if re.fullmatch(r"\*\*.*\*\*", s):
            s = s.replace("** **", " ")
        h = s.strip("*_ ")
        if len(h) < 125 and "..." not in h:
            if re.fullmatch(
                r"(?:[IVXІХ]+|[0-9]+)\s+(?:боб|бөлім|бап)\b.*|(?:Глава|Chapter|Боб)\s+[\dIVX]+\b.*|[А-ЯЁЎҚҲҒ]+ БЎЛИМ\b.*",
                h,
                re.I,
            ):
                s = "## " + h
            elif re.fullmatch(
                r"(?:\d+[ -]модда|(?:Статья|Article)\s+\d+)[. :]*", h, re.I
            ):
                s = "### " + h
            elif re.fullmatch(r"(?:Шарҳ|Хулоса)\s*:", h):
                s = "#### " + h
        if s.startswith("#") and out and out[-1]:
            out.append("")
        prev = out[-1] if out else ""
        if prev == s and AR.search(s) and len(s) >= 16 and reading.noise(s) > 0:
            continue
        # Keep the second reading available for review without repeating it in prose.
        if (
            variants is not None
            and 35 < len(prev) < 600
            and 35 < len(s) < 600
            and AR.search(prev)
            and AR.search(s)
            and not CYR.search(prev + s)
            and reading.noise(prev + s) > 0
        ):
            left, right = map(checkrefs.letters, (prev, s))
            if (
                min(len(left), len(right)) >= 28
                and SequenceMatcher(None, left, right).ratio() >= 0.86
            ):
                variants.append(s)
                out[-1] += f" ⟦V{len(variants)}⟧"
                continue
        if (
            prev
            and not prev.startswith(("#", ">", "- ", "* "))
            and not prev.endswith(("  ", "\\"))
            and re.search(r"[а-яёўқғҳ,]$", prev)
            and re.match(r"[а-яёўқғҳ]", s)
        ):
            out[-1] = prev + " " + s
        else:
            out.append(s)
        if s.startswith("#"):
            out.append("")
    return "\n".join(out).strip()


def compact(s):
    return "".join(ud.normalize("NFC", s).split())


def assess(quote, verses):
    if not quote:
        return "нет привязанного арабского фрагмента"
    full = " ".join(verses)
    if " ".join(ud.normalize("NFC", quote).split()) == " ".join(ud.normalize("NFC", full).split()):
        return "совпадает с огласовками с сохранением границ слов"
    found, method = quran_verify.matched_excerpt(quote, full)
    if method == "rtl":
        return "совпадает после исправления порядка RTL"
    if found and quran_verify.words(quote) != quran_verify.words(found):
        return "требуется сверка границ слов"
    if found == full:
        return "буквы совпадают, знаки или огласовки различаются"
    if found:
        return "совпадает фрагмент по буквам"
    return "требуется сверка"


def quote_candidates(before):
    """Separate nearby Arabic passages; do not merge distant quotes or translations."""
    blocks = []
    current = []
    for line in reversed(before.splitlines()):
        line = line.strip()
        if line.startswith("#"):
            break
        if line.startswith("<!-- PdfScan source page:"):
            if current:
                blocks.append("\n".join(reversed(current)))
                current = []
            break
        n = len(AR.findall(ud.normalize("NFKC", line)))
        other = len(CYR.findall(line)) + len(LAT.findall(line))
        if n >= 3 and n >= max(3, other * 2):
            current.append(line)
        elif current:
            blocks.append("\n".join(reversed(current)))
            current = []
        if len(blocks) >= 5:
            break
    if current and len(blocks) < 5:
        blocks.append("\n".join(reversed(current)))
    return blocks


def choose_quote(before, verses, allow_alternative=False):
    candidates = quote_candidates(before)
    # First prefer the original digital reading, then try OCR alternatives
    # only if the verse reference is independently established.
    statuses = ("совпадает с огласовками", "буквы совпадают", "совпадает фрагмент", "совпадает после исправления")
    for q in candidates:
        if assess(q, verses).startswith(statuses):
            return q
    if allow_alternative:
        section = re.split(r"(?m)^\s*(?:<!-- PdfScan source page: \d+ -->|#{1,6}[ \t].*)\s*$",before)[-1]
        alternatives=[]
        for line in reversed(section.splitlines()):
            value=arabic_quality.unpack_candidate(line)
            if value:
                alternatives.append(value)
            if len(alternatives)>=5:
                break
        for q in alternatives:
            if assess(q, verses).startswith(statuses):
                return q
    return candidates[0] if candidates else ""


def unmatched(quote, verses, start):
    # Approximate alignment is used for warnings only. Each matching position
    # can support at most one verse, in source order.
    def norm(x):
        return re.sub("[اأإآٱ]", "", checkrefs.letters(x)).replace("ى", "ي")

    texts = list(map(norm, verses))
    ref = "".join(texts)
    candidate = norm(quote)
    if ref in candidate:
        return []
    if len(ref) * len(candidate) > 3500000:
        return ["(длинный диапазон, нужна ручная проверка)"]
    matched = bytearray(len(ref))
    for a, b, n in SequenceMatcher(
        None, ref, candidate, autojunk=False
    ).get_matching_blocks():
        if n >= 3:
            matched[a : a + n] = bytes([1]) * n
    pos = 0
    missing = []
    for i, verse in enumerate(texts, start):
        end = pos + len(verse)
        if sum(matched[pos:end]) < 0.4 * len(verse) and verse not in candidate:
            missing.append(str(i))
        pos = end
    return missing


def unlabelled_matches(text, verses):
    """Report only unique literal letter matches; no speculative fuzzy attribution."""
    if not verses:
        return []
    import citations
    index = [(key, citations.skeleton(value)) for key, value in verses.items()]
    matches = []
    seen = set()
    page = None
    blocks = []
    current = []
    end = 0
    offset = 0
    for line in text.splitlines(keepends=True):
        marker = re.fullmatch(r"<!-- PdfScan source page: (\d+) -->\s*", line)
        n = len(AR.findall(line))
        other = len(CYR.findall(line)) + len(LAT.findall(line))
        if n >= 3 and n >= max(3, other * 2) and not marker:
            current.append(line.strip())
            end = offset + len(line)
        elif line.strip():
            if current:
                blocks.append((page, " ".join(current), end))
                current = []
            if marker:
                page = int(marker[1])
        offset += len(line)
    if current:
        blocks.append((page, " ".join(current), end))
    for page, block, end in blocks[:1000]:
        quote = citations.skeleton(block)
        if not 24 <= len(quote) <= 1500 or reading.noise(block) >= 5:
            continue
        if REF.search(block) or REF.search(text[end:end + 600]):
            continue
        candidates = [key for key, value in index if quote in value]
        if len(candidates) != 1:
            continue
        key = candidates[0]
        if (key, page) not in seen:
            seen.add((key, page))
            matches.append((key, page))
        if len(matches) >= 100:
            break
    return matches


def prepare(text):
    if MARKER in text.splitlines():
        return text, "Сверка уже включена."
    # Preserve the extracted author text. Old word substitutions and fuzzy
    # duplicate removal are not safe for primary religious source material.
    variants = []
    body = checkrefs.number_references(text.strip())
    try:
        db, names = checkrefs.database()
    except (OSError, ValueError, ParseError):
        db, names = {}, {}
    appendix = {}
    counts = Counter()
    result = []
    prev_end = 0
    serial = 0
    inline_count = 0
    fallback_count = 0
    inline_full = set()
    deferred = {}
    accepted_ocr = 0
    for m in REF.finditer(body):
        if (
            not m[4]
            and not re.search(
                r"[ء-يА-Яа-яA-Za-z]", body[max(0, m.start() - 120) : m.start()]
            )
            and not re.search("[ء-ي]", body[m.end() : m.end() + 120])
        ):
            continue
        a, b, c = m.groups()[:3] if m[1] else m.groups()[3:]
        n, start, end = int(a), int(b), int(c or b)
        if not (
            0 < n < len(checkrefs.LIMITS) and 1 <= start <= end <= checkrefs.LIMITS[n]
        ):
            if m[4]:
                counts["invalid_number"] += 1
            continue
        if not db:
            continue
        if end - start >= 30 or serial >= 2000:
            counts["skipped"] += 1
            continue
        before = body[max(prev_end, m.start() - 3500) : m.start()]
        # A nearby passage is only a candidate, not evidence that the author cited it.
        if any((n, i) not in db for i in range(start, end+1)):
            counts["skipped"] += 1
            continue
        verses = [db[n, i] for i in range(start, end + 1)]
        prefix = body[max(0, m.start() - 180):m.start()]
        key = f"{n}:{start}" + (f"–{end}" if start != end else "")
        explicit = bool(m[4]) or citations.label(prefix, names, checkrefs.LIMITS).rstrip().endswith(f"[{key}]")
        quote = choose_quote(before, verses, allow_alternative=explicit)
        status = assess(quote, verses)
        target, _ = quran_verify.matched_excerpt(quote, " ".join(verses))
        detail = quran_verify.differences(quote, target) if target else ""
        if detail:
            status += ". " + detail
        from_ocr = bool(quote and quote not in quote_candidates(before))
        if from_ocr:
            accepted_ocr += 1
        matched, method = quran_verify.matched_excerpt(quote, verses[0]) if start == end else (None, "")
        # A bare numerical bracket can be a hadith or a footnote reference.
        # Without explicit surah evidence or literal Quran match, leave it unchanged.
        if not explicit and not matched and not status.startswith(("совпадает с огласовками", "буквы совпадают", "совпадает фрагмент")):
            continue
        if start < end and quote:
            missing = unmatched(quote, verses, start)
            if missing:
                status += ". Не удалось опознать в тексте номера " + ", ".join(missing)
        counts[status.split(".")[0]] += 1
        serial += 1
        result.extend(
            (
                body[prev_end : m.end()],
                f" ⟦Q{serial}"
                + ("?" if detail or status.startswith(("требуется", "нет ")) else "")
                + "⟧",
            )
        )
        prev_end = m.end()
        # Insert after the source line, never inside an author sentence.
        tail = re.match(r"[ \t.,;:»”)*_]*(?=\n|$)", body[prev_end:])
        if start == end and (matched or explicit):
            partial = bool(re.search(r"(?:оятдан|oyatdan|аят[ауы]?\s*фрагмент|часть\s*аята|part\s+of\s+(?:the\s+)?verse|جزء\s+من\s+الآية)", prefix, re.I))
            annotation = quran_verify.reference_note(n, start, end, quote, verses, partial=partial, force=from_ocr)
            if annotation:
                if tail is not None:
                    result.extend((tail[0], annotation))
                    prev_end += len(tail[0])
                else:
                    deferred[serial] = annotation
                inline_count += 1
                if not matched:
                    fallback_count += 1
            if matched == verses[0] or (annotation and not matched):
                inline_full.add((n, start))
        if start < end and explicit:
            annotation = quran_verify.range_note(n, start, end, quote, verses, explicit=True)
            if annotation:
                if tail is not None:
                    result.extend((tail[0], annotation))
                    prev_end += len(tail[0])
                else:
                    deferred[serial] = annotation
                inline_count += 1
                if not status.startswith(("совпадает с огласовками", "буквы совпадают")):
                    fallback_count += 1
                inline_full.update((n, i) for i in range(start, end+1))
        label = f"{n}:{start}" + (f"–{end}" if start != end else "")
        appendix.setdefault(label, []).append(f"- Q{serial} — {status}" + ("; подтверждён вариант OCR, цифровой текст сохранён" if from_ocr else ""))
    result.append(body[prev_end:])
    if deferred:
        main = []
        for line in "".join(result).splitlines(keepends=True):
            main.append(line)
            for m in re.finditer(r"⟦Q(\d+)\??⟧", line):
                if annotation := deferred.get(int(m[1])):
                    main.append(annotation)
        result = main
    inferred = unlabelled_matches(body, db)
    for (n, i), page in inferred:
        location = f"стр. PDF {page}" if page is not None else "номер страницы не указан"
        appendix.setdefault(f"{n}:{i}", []).append("- Возможная цитата без ссылки: уникальное буквенное совпадение после нормализации · " + location + ". Требуется сверка контекста.")
    hadith_report, hadith_count = hadith_refs.appendix(body)
    notes = []
    if not db:
        notes.append("База Tanzil недоступна. Сверка не выполнена.")
    if inline_count:
        notes.append(f"Огласованные эталонные цитаты рядом со ссылками — {inline_count}. Из них эталонов по явной ссылке без подтверждённых границ — {fallback_count}. Исходное чтение сохранено; эталон отмечен как служебный.")
    if accepted_ocr:
        notes.append(f"Вариантов OCR подтверждено по указанным аятам — {accepted_ocr}.")
    if inferred:
        notes.append(f"Найдено уникальных буквенных совпадений без ссылки — {len(inferred)}. Это кандидаты, не подтверждение цитирования.")
    if counts["invalid_number"]:
        notes.append(f"Ссылок вне диапазона сур или аятов — {counts['invalid_number']}. Сверить номера с оригиналом.")
    if counts["skipped"]:
        notes.append(f"Пропущено ссылок из-за лимита — {counts['skipped']}.")
    suspicious = sum(reading.noise(l) > 0 for l in body.splitlines() if AR.search(l))
    if suspicious:
        notes.append(
            f"Строк с признаками ошибок арабского распознавания — {suspicious}."
        )
    if appendix or notes or variants or hadith_report:
        result.extend(
            [
                "\n\n---\n\n",
                MARKER,
                "\n\n## Служебная сверка PdfScan\n\n",
                "Этот раздел добавлен программой и не входит в книгу. Метки Q указывают на ссылки. Вопросительный знак означает расхождение или отсутствие найденной цитаты. Сравнение использует ближайший предшествующий арабский блок. Цифровое чтение сохранено; варианты OCR используются только при подтверждённом совпадении с указанным аятом. Огласованные вставки из Tanzil отделены от авторского текста. При явной ссылке и повреждённой цитате приведён полный аят для сверки; это не подтверждает границы цитирования. Короткие диапазоны могут быть приведены рядом со ссылкой, длинные — в приложении. Переводы и хадисы не проверялись.\n\n",
                "\n\n".join(notes),
            ]
        )
    if hadith_report:
        result.append("\n\n" + hadith_report + "\n")
    if variants:
        result.append("\n\n### Возможные дубли распознавания\n")
        for i, variant in enumerate(variants, 1):
            result.append(f"\n**V{i}**\n\n{variant}\n")
    if appendix:
        result.append(
            "\n\nИсточник — [Tanzil Project](https://tanzil.net/), Uthmani 1.1. Ниже приведены полные аяты для сверки, если они ещё не приведены целиком в основном тексте.\n"
        )
        printed = set(inline_full)
        for label, items in appendix.items():
            n, start, *tail = map(int, re.split("[:–]", label))
            result.append(
                f"\n### [{label}](https://tanzil.net/#{n}:{start})\n\n"
                + "\n".join(items)
                + "\n"
            )
            for i in range(start, (tail or [start])[0] + 1):
                if (n, i) not in printed:
                    result.append(f"\n**{n}:{i}**\n\n{db[n, i]}\n")
                    printed.add((n, i))
        notice = Path("q.txt").read_text().split("# PLEASE DO NOT REMOVE", 1)
        if len(notice) == 2:
            result.append(
                "\n~~~text\n# PLEASE DO NOT REMOVE" + notice[1].rstrip() + "\n~~~\n"
            )
    return (
        arabic_quality.strip_candidates("".join(result)).rstrip() + "\n",
        f"Ссылок на аяты для сверки — {serial}. Расхождений — {counts['требуется сверка']}. Без цитаты рядом — {counts['нет привязанного арабского фрагмента']}. Возможных ссылок на хадисы — {hadith_count} (не сверены). "
        + " ".join(notes),
    )
