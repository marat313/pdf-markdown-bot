"""Reference Quran excerpts without guessing missing author text.

The canonical text is copied verbatim from the local Tanzil Uthmani corpus.
Normalization is used solely for comparisons, never on the exported reference.
"""
import re
import unicodedata as ud


def key(text):
    text = ud.normalize("NFKC", text).translate(str.maketrans("ٱىیک", "ايي ك".replace(" ", "")))
    return "".join(c for c in text if "\u0621" <= c <= "\u063a" or "\u0641" <= c <= "\u064a")


def excerpt(quote, verse):
    """Return a unique, whole-word canonical span or None."""
    q = key(quote)
    if not q:
        return None
    if q == key(verse):
        return verse
    if len(q) < 10:
        return None
    tokens = [(m.start(), m.end(), key(m[0])) for m in re.finditer(r"\S+", verse)]
    # Only spans on word boundaries. Preserve punctuation/diacritics in the
    # original dataset substring. Never use approximate alignment to rewrite.
    matches = set()
    for i, (start, _, first) in enumerate(tokens):
        if not first or not q.startswith(first):
            continue
        joined = ""
        for _, end, word in tokens[i:]:
            joined += word
            if len(joined) > len(q):
                break
            if joined == q:
                matches.add((start, end))
    if len(matches) != 1:
        return None
    start, end = next(iter(matches))
    return verse[start:end]


def matched_excerpt(quote, verse):
    """Literal comparison; repair only a proven reversal of word order."""
    normalized = ud.normalize("NFKC", quote).strip()
    if not normalized or any(c.isalpha() and not ("\u0600" <= c <= "\u08ff") for c in normalized):
        return None, ""
    if re.search(r"\d|[�\ue000-\uf8ff]", normalized):
        return None, ""
    found = excerpt(quote, verse)
    if found:
        return found, "literal"
    words = normalized.split()
    if len(words) < 4 or len(key(normalized)) < 16:
        return None, ""
    # Only reverse whole words or whole lines. Never permute letters or
    # perform fuzzy substitution. The result must match one canonical span.
    readings = [" ".join(reversed(words))]
    lines = normalized.splitlines()
    if len(lines) > 1:
        readings.append(" ".join(reversed(lines)))
    matches = {v for r in readings if (v := excerpt(r, verse))}
    return (matches.pop(), "rtl") if len(matches) == 1 else (None, "")


def reference_note(n, start, end, quote, verses, partial=False, force=False):
    """Return a clearly marked annotation; never claim an uncertain match."""
    if start != end:
        return ""
    verse = verses[0]
    found, method = matched_excerpt(quote, verse)
    if method == "rtl":
        label = "Эталон совпавшего фрагмента; подтверждён обратный порядок слов или строк"
    elif found and found == verse and not partial:
        if not force and ud.normalize("NFC", quote).strip() == ud.normalize("NFC", verse).strip():
            return ""
        label = "Эталон полного аята; буквы совпадают после нормализации"
    elif found and found != verse:
        label = "Эталон совпавшего фрагмента; границы сверены по буквам"
    else:
        found = verse
        label = ("Полный аят для сверки; автор цитирует часть, её границы не подтверждены"
                 if partial else "Полный аят для сверки; исходная цитата не подтверждена")
    return (f"\n\n> **{label} — [{n}:{start}](https://tanzil.net/#{n}:{start}) (Tanzil, Uthmani):**"
            f"\n>\n> {found}\n\n")


def range_note(n, start, end, quote, verses, explicit=False):
    """Short, explicit range only. Longer ranges stay in the appendix.

    Do not represent a full reference range as the author's quotation.
    """
    if not explicit or not 1 <= end-start <= 2 or len(verses) != end-start+1:
        return ""
    full = " ".join(verses)
    if matched_excerpt(quote, full)[0] == full:
        label = "Эталон диапазона; буквенное совпадение подтверждено"
    else:
        label = "Полный диапазон для сверки; границы исходной цитаты не подтверждены"
    lines = [f"> **{label} — [{n}:{start}–{end}](https://tanzil.net/#{n}:{start}) (Tanzil, Uthmani):**"]
    for i, verse in enumerate(verses,start):
        lines.extend((">",f"> **{n}:{i}** {verse}"))
    return "\n\n" + "\n".join(lines) + "\n\n"


def words(text):
    return [word for token in text.split() if (word := key(token))]


def differences(quote, target):
    """Report differences, never supply replacement text."""
    def marks(text):
        result = []
        for c in ud.normalize("NFC", text):
            if key(c):
                result.append([])
            elif ud.category(c).startswith("M") and result:
                result[-1].append(c)
        return result

    issues = []
    if words(quote) != words(target):
        issues.append("сверить границы или порядок слов")
    if marks(quote) != marks(target):
        issues.append("различаются огласовки или надстрочные знаки")
    if not issues and ud.normalize("NFC", "".join(quote.split())) != ud.normalize("NFC", "".join(target.split())):
        issues.append("различается написание или пунктуация")
    return ", ".join(issues)
