"""Conservative selection of independent digital and OCR readings.

A mixed-script page must not be reduced to the OCR output simply because one
Arabic quote is damaged. Never silently replace a usable prose layer.
"""
import re
import unicodedata as ud
from collections import Counter

CYR = re.compile(r"[\u0400-\u052f]+")
LAT = re.compile(r"[A-Za-zÀ-ɏ]+")
AR = re.compile(r"[\u0621-\u064a\u0750-\u077f\u08a0-\u08ff]+")
BAD = re.compile(r"[\ufffd-\uffff\ue000-\uf8ff□]")
BIDI = re.compile(r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def normalize(text):
    return BIDI.sub("", re.sub(r"[\ufb50-\ufdff\ufe70-\ufefc]",
                               lambda m: ud.normalize("NFKC", m[0]), text))


def prose(text):
    """Dominant script and its meaningful words, ignoring short symbols."""
    value = normalize(text).casefold()
    groups = {name: Counter(w for w in regex.findall(value) if len(w) >= 3)
              for name, regex in (("cyrl", CYR), ("latin", LAT), ("arabic", AR))}
    script = max(groups, key=lambda x: sum(groups[x].values()))
    return script, groups[script]


def retained(source, candidate):
    script, words = prose(source)
    if not words:
        return 0.0
    regex = {"cyrl": CYR, "latin": LAT, "arabic": AR}[script]
    alt = Counter(w for w in regex.findall(normalize(candidate).casefold()) if len(w) >= 3)
    return sum((words & alt).values()) / sum(words.values())


def prefer_ocr(raw, alt, score, force=False):
    if not alt or score < (35 if not raw else 60):
        return False
    if force or not raw:
        return True
    if len(alt) < 30:
        return False
    _, words = prose(raw)
    n = sum(words.values())
    if n < 8:
        return score >= 65 and len(alt) > max(30, len(raw) * 1.5)
    # A reliable body needs evidence that its words survived.
    overlap = retained(raw, alt)
    ar_raw = sum(map(len, AR.findall(normalize(raw))))
    ar_alt = sum(map(len, AR.findall(normalize(alt))))
    if ar_raw >= 5 and ar_alt < ar_raw * .6:
        return False
    if BAD.search(raw):
        return score >= 70 and overlap >= .80 and len(BAD.findall(alt)) < len(BAD.findall(raw))
    return score >= 85 and overlap >= .95 and len(alt) >= len(raw) * 1.15


def recurring_image_pages(lines):
    """Pages containing raster images. Repeated small graphics still remain
    flagged, but do not alone justify replacing a valid digital text layer."""
    return {int(r[0]) - 1 for line in lines if len(r := line.split()) > 4
            and r[0].isdigit() and r[2] == b"image" and int(r[3]) >= 55}


def margin_key(text):
    text = normalize(text).strip().casefold()
    if AR.search(text) or len(text) > 110:
        return ""
    if re.fullmatch(r"[-–—]?\s*\d{1,5}\s*[-–—]?", text):
        return "#"
    text = re.sub(r"^\d{1,5}\s+|\s+\d{1,5}$", "", text)
    return re.sub(r"\s+", " ", text).strip()


def margin_sample(xml):
    # Poppler's bounding boxes, not an arbitrary top/bottom line count.
    from xml.etree import ElementTree as ET
    root = ET.fromstring(xml)
    out = set()
    for page in root.findall(".//{*}page"):
        height = float(page.attrib["height"])
        for line in page.findall(".//{*}line"):
            top, bottom = float(line.attrib["yMin"]), float(line.attrib["yMax"])
            side = "top" if bottom <= .10 * height else "bottom" if top >= .90 * height else ""
            if side:
                value = " ".join("".join(w.itertext()) for w in line.findall("{*}word"))
                key = margin_key(value)
                if key:
                    out.add((side, key))
    return out


def remove_margins(text, repeated):
    # Only remove exact repeated marginal strings at the respective boundary.
    # Require enough remaining content; keep single-line title/cover pages.
    lines = text.splitlines()
    nonempty = [i for i, line in enumerate(lines) if line.strip()]
    if len(nonempty) < 5:
        return text
    remove = set()
    for side, positions in (("top", nonempty[:2]), ("bottom", nonempty[-2:])):
        for i in positions:
            key = margin_key(lines[i])
            if (side, key) in repeated:
                remove.add(i)
    return "\n".join(line for i, line in enumerate(lines) if i not in remove).strip()
