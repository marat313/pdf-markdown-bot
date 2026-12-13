"""Detect explicit hadith collection references; never invent or grade a hadith.

Numbering depends on edition. A detected collection/number is a candidate for
manual verification, not evidence that the quotation is correct or authentic.
No document contents are sent to external APIs.
"""
import re

# Longer collection names take precedence over a bare author's name.
ALIASES = {
    "bukhari": r"(?:sahih\s+(?:al[- ]?)?|са[хҳ]и[хҳ]\s+(?:аль[- ]?)?|صحيح\s+)?(?:al[- ]?|аль[- ]?|ال)?(?:bukhari|buxoriy|buhari|бухари|бухорий|бухарий|بخاري)",
    "muslim": r"(?:sahih\s+|са[хҳ]и[хҳ]\s+|صحيح\s+)?(?:muslim|муслим|муслимий|مسلم)",
    "abudawud": r"(?:sunan\s+|сунан\s+|سنن\s+)?(?:abu[- ]?dawud|abu[- ]?daud|abu[- ]?dovud|абу[- ]?дауд|абу[- ]?довуд|абу[- ]?давуд|أبي\s+داود|أبو\s+داود)",
    "tirmidhi": r"(?:sunan\s+|jami[‘'’]?\s+|сунан\s+|جامع\s+)?(?:al[- ]?|ат[- ]?|ال)?(?:tirmidhi|termiziy|tirmizi|термизи|термизий|тирмизи|ترمذي)",
    "nasai": r"(?:sunan\s+|сунан\s+|سنن\s+)?(?:an[- ]?|ан[- ]?|ال)?(?:nasai|nasa[iy]iy|nasoiy|nasa’i|naso‘i|насаи|насои|насаий|насоий|ан-насоий|نسائي)",
    "ibnmajah": r"(?:sunan\s+|сунан\s+|سنن\s+)?(?:ibn[- ]?majah|ibn[- ]?moja|ибн[- ]?маджа|ибн[- ]?мажа|ибн[- ]?можа|ابن\s+ماجه)",
    "adab": r"(?:al[- ]?|аль[- ]?|ال)?(?:adab[- ]?(?:al[- ]?)?mufrad|адаб[- ]?(?:аль[- ]?)?муфрад|أدب\s+المفرد)",
    "ahmad": r"(?:musnad\s+|муснад\s+|مسند\s+)?(?:ahmad|ahmad ibn hanbal|аҳмад|ахмад|أحمد)",
    "hakim": r"(?:al[- ]?|аль[- ]?|ال)?(?:hakim|hokim|ҳаким|ҳоким|хаким|حاكم)",
    "darimi": r"(?:ad[- ]?|ад[- ]?|ال)?(?:darimi|dorimiy|доримий|дарими|دارمي)",
    "bayhaqi": r"(?:al[- ]?|аль[- ]?|ال)?(?:bayhaqi|bayhaqiy|bayhaqi[y]?|байхаки|байҳақий|بيهقي)",
    "tabarani": r"(?:at[- ]?|ат[- ]?|ال)?(?:tabarani|tabaroniy|табарани|табароний|طبراني)",
    "ibnhibban": r"(?:ibn[- ]?hibban|ibn[- ]?hibbon|ибн[- ]?хиббан|ибн[- ]?ҳиббон|ابن\s+حبان)",
    "riyad": r"(?:riy[aо]d(?:us|as)?[- ]?(?:al[- ]?)?s[aо]li[hx]i[nm]|ри[яё]д(?:ус|ас)?[- ]?сали[хҳ]ин|رياض\s+الصالحين)",
}
MARK = r"(?:hadith|hadis|ҳадис|хадис|хади[сc]|حديث|رقم)"
PATTERNS = [(name, re.compile(
    rf"(?<!\w)(?P<collection>{alias})(?:[ \t]*[,،;:]?[ \t]*)(?:{MARK}[ \t]*[:№#]?[ \t]*|[№#][ \t]*)?(?P<num>\d{{1,6}})(?!\d)(?:[ \t]*[-–]?[ \t]*{MARK}\b)?(?![\d\w]|[ \t]*[/:\-–][ \t]*\d)",
    re.I,
)) for name, alias in ALIASES.items()]


def candidates(text):
    # Formatting delimiters must not hide a source name or a number.
    plain = re.sub(r"[*_]", "", text)
    found = {}
    for collection, pattern in PATTERNS:
        for m in pattern.finditer(plain):
            if len(found) >= 500:
                break
            number = int(m["num"])
            if number <= 0:
                continue
            key = collection, number
            found.setdefault(key, (m["collection"], number))
    return [(collection, n, printed) for (collection, n), (printed, _) in found.items()]


def ordered_names(span):
    """Collection order follows the printed attribution, not dictionary order."""
    found = []
    for name, alias in ALIASES.items():
        match = re.search(r"(?<!\w)" + alias + r"(?!\w)", span, re.I)
        if match:
            found.append((match.start(), name))
    return tuple(name for _, name in sorted(found))


def unnumbered(text):
    plain = re.sub(r"[*_]", "", text)
    # Require explicit transmission language or a citation in parentheses.
    # This avoids interpreting every mention of an imam as a hadith citation.
    cue = re.compile(r"(?:ривоят\w*|rivoyat\w*|переда[лн]\w*|reported\s+by|narrated\s+by|رواه|أخرجه|متفق\s+عليه)", re.I)
    out = {}
    for m in re.finditer(r"\([^()]{2,180}\)", plain, re.S):
        span = " ".join(m[0].split())
        if not cue.search(span):
            continue
        names = ordered_names(span)
        if names:
            out.setdefault(span, names)
        if len(out) >= 500:
            break
    return list(out.items())


def occurrences(text):
    """Report each reference with its PDF page, not just distinct spellings."""
    chunks = re.split(r"<!-- PdfScan source page: (\d+) -->", text)
    pages = [(None, chunks[0])] + [(int(chunks[i]), chunks[i+1]) for i in range(1, len(chunks), 2)]
    out = []
    cue = re.compile(r"(?:ривоят\w*|rivoyat\w*|переда[лн]\w*|reported\s+by|narrated\s+by|رواه|أخرجه|متفق\s+عليه)", re.I)
    for page, body in pages:
        plain = re.sub(r"[*_]", "", body)
        found = []
        numbered = []
        for collection, pattern in PATTERNS:
            for m in pattern.finditer(plain):
                n = int(m["num"])
                if n > 0:
                    numbered.append((m.start(), m.end()))
                    found.append((m.start(), page, " ".join(m[0].split()), (collection,), n))
        for m in re.finditer(r"\([^()]{2,180}\)", plain, re.S):
            if any(a < m.end() and b > m.start() for a, b in numbered):
                continue
            span = " ".join(m[0].split())
            if not cue.search(span):
                continue
            names = ordered_names(span)
            if names:
                found.append((m.start(), page, span, names, None))
        out.extend(sorted(found))
    return out


def appendix(text):
    refs = occurrences(text)
    if not refs:
        return "", 0
    lines = ["## Ссылки на хадисы — требуется сверка",
             "Найдены указания на передачу хадисов. Каждое вхождение учтено отдельно. "
             "Это ссылки из книги, а не подтверждение текста, иснада или степени достоверности. "
             "Нумерация разных изданий может отличаться. "
             "Текст хадисов не заменялся. Источник для самостоятельной сверки: https://sunnah.com/."]
    for idx, (_, page, printed, collections, number) in enumerate(refs[:1000], 1):
        where = f"стр. PDF {page} · " if page else ""
        num = f"номер {number}" if number else "номер не установлен"
        lines.append(f"- H{idx} · {where}{printed} (источники: {', '.join(collections)}; {num}, не сверено)")
    if len(refs) > 1000:
        lines.append(f"Показано 1000 из {len(refs)} вхождений.")
    return "\n\n".join(lines), len(refs)
