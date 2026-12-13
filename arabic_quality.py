"""Detect corrupt mixed-script Arabic without guessing a font's character map."""
import re
import unicodedata as ud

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
    return tuple("".join(str(ud.decimal(c)) for c in m[0])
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


# Alternative OCR reading is carried only until the book-level reference pass.
# Encoding prevents Markdown, citation or layout parsers from treating it as prose.
import base64

CANDIDATE = re.compile(r"<!-- PdfScan OCR candidate: ([A-Za-z0-9+/=]+) -->")


def pack_candidate(source, candidate):
    if not candidate or len(candidate)>12000 or normal(source)==normal(candidate):
        return source
    encoded=base64.b64encode(candidate.encode("utf-8")).decode("ascii")
    return source+"\n"+f"<!-- PdfScan OCR candidate: {encoded} -->"


def unpack_candidate(line):
    m=CANDIDATE.fullmatch(line.strip())
    if not m:
        return None
    try:
        return base64.b64decode(m[1],validate=True).decode("utf-8")
    except (ValueError,UnicodeError):
        return None


def strip_candidates(text):
    return re.sub(r"(?m)^[ \t]*"+CANDIDATE.pattern+r"[ \t]*\n?", "", text)


def reference_repair(source, candidate):
    """A bibliographic Arabic reference is not Quran prose.

    Preserve the existing spatial number repair for an explicitly named
    surah reference; do not extend this exception to ordinary quotations.
    """
    if not numbers(source) or numbers(source)!=numbers(candidate):
        return False
    if not (re.search(r"[\ufb50-\ufdff\ufe70-\ufefc]",source)
            and (re.search(r"سورة|الآية|آية|آیه",candidate) or re.fullmatch(r"\s*[\[(].+[:،,]\s*\d+[\])]\s*",candidate))):
        return False
    import citations, checkrefs
    labelled=citations.label(candidate,checkrefs.ALIASES,checkrefs.LIMITS)
    return labelled!=candidate
