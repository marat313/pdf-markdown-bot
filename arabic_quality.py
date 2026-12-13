"""Detect corrupt mixed-script Arabic without guessing a font's character map."""
import re
import unicodedata as ud
from collections import Counter

AR = re.compile(r"[\u0621-\u063a\u0641-\u064a\u066e-\u06d3\u06fa-\u06fc\u0750-\u077f\u08a0-\u08ff]")
BAD = re.compile(r"[\ufffd-\uffff\ue000-\uf8ff□]")
MARKS = re.compile(r"[\u064b-\u065f\u0670]")


def normal(s):
    # Normalize presentation forms for comparison only, not for output.
    return ud.normalize("NFKC", s.replace("ﷺ", " ").replace("ﷻ", " "))


def foreign_count(s):
    return sum(c.isalpha() and not AR.fullmatch(c) for c in normal(s))


def arabic_count(s):
    return len(AR.findall(normal(s)))


def corrupt(s):
    """Foreign glyphs inside a dominantly Arabic line or word are evidence.
    A legitimate Latin/Cyrillic paragraph with an Arabic phrase is not."""
    s = normal(s)
    n = arabic_count(s)
    if n < 3:
        return False
    if BAD.search(s):
        return True
    f = foreign_count(s)
    if n >= 6 and f and n >= 2*f:
        return True
    # Look for script changes inside one token, including attached marks.
    for token in s.split():
        a, b = arabic_count(token), foreign_count(token)
        if a >= 2 and b and a >= b:
            return True
    return False


def dominant(s):
    a = arabic_count(s)
    return a >= 6 and a >= 2 * foreign_count(s)


def numbers(s):
    # Preserve ordinary/Arabic-Indic verse and footnote digits, including
    # order of occurrences. Never use OCR to silently remove them.
    return Counter("".join(str(ud.decimal(c)) for c in m[0])
                   for m in re.finditer(r"\d+", s))


def suitable(source, candidate):
    """Quality gate for a single source region, not an accuracy guarantee."""
    a, b = arabic_count(source), arabic_count(candidate)
    if not dominant(source) or not corrupt(source) or corrupt(candidate):
        return False
    if foreign_count(candidate) or BAD.search(candidate) or b < 6:
        return False
    if not .70*a <= b <= 2.2*(a+foreign_count(source)):
        return False
    if numbers(source) != numbers(candidate):
        return False
    if any(source.count(c) > candidate.count(c) for c in "ﷺﷻ۝﴿﴾"):
        return False
    return True
