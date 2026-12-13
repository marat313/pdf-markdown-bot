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


def reference_note(n, start, end, quote, verses, partial=False):
    """Return a clearly marked annotation; never claim an uncertain match."""
    if start != end:
        return ""
    verse = verses[0]
    found = excerpt(quote, verse)
    if found and found == verse and not partial:
        if ud.normalize("NFC", quote).strip() == ud.normalize("NFC", verse).strip():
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
