"""Local reference checks only. The original quotation is never edited."""

import re, unicodedata as ud
from pathlib import Path
from functools import lru_cache
import xml.etree.ElementTree as ET


ALIASES = {
    "лайл": 92,
    "ғофир": 40,
    "ҳижр": 15,
    "луқмон": 31,
    "таҳрим": 66,
    "мўминун": 23,
    "марям": 19,
    "каһф": 18,
    "гафир": 40,
    "люкман": 31,
    "мариам": 19,
    "лайль": 92,
    "тахрим": 66,
    "хиджр": 15,
    "муъминун": 23,
    "kahf": 18,
    "каҳф": 18,
    "қаҳф": 18,
    "қасас": 28,
    "тоҳо": 20,
    "тоҳа": 20,
    "бақара": 2,
    "тавба": 9,
    "ҳаж": 22,
    "анфол": 8,
    "фатҳ": 48,
    "юсуф": 12,
    "аҳзоб": 33,
    "нур": 24,
    "нисо": 4,
    "муҳаммад": 47,
    "ҳашр": 59,
    "моида": 5,
    "анъом": 6,
    "аъроф": 7,
    "намл": 27,
    "наҳл": 16,
    "анбиё": 21,
    "фурқон": 25,
    "ҳужурот": 49,
    "мумтаҳана": 60,
    "ҳуд": 11,
    "юнус": 10,
    "таҳо": 20,
    "мунофиқун": 63,
    "исро": 17,
    "шуаро": 26,
    "алайл": 92,
    "кахф": 18,
    "каф": 50,
    "haj": 22,
    "хадж": 22,
    "hajj": 22,
    "бакара": 2,
    "baqara": 2,
    "фатиха": 1,
    "fotiha": 1,
    "ихлас": 112,
    "ixlos": 112,
    "ясин": 36,
    "ниса": 4,
    "анфаль": 8,
    "имран": 3,
}

# Verse counts from Tanzil metadata, also available when downloads fail.
LIMITS = (
    0,
    7,
    286,
    200,
    176,
    120,
    165,
    206,
    75,
    129,
    109,
    123,
    111,
    43,
    52,
    99,
    128,
    111,
    110,
    98,
    135,
    112,
    78,
    118,
    64,
    77,
    227,
    93,
    88,
    69,
    60,
    34,
    30,
    73,
    54,
    45,
    83,
    182,
    88,
    75,
    85,
    54,
    53,
    89,
    59,
    37,
    35,
    38,
    29,
    18,
    45,
    60,
    49,
    62,
    55,
    78,
    96,
    29,
    22,
    24,
    13,
    14,
    11,
    11,
    18,
    12,
    12,
    30,
    52,
    52,
    44,
    28,
    28,
    20,
    56,
    40,
    31,
    50,
    40,
    46,
    42,
    29,
    19,
    36,
    25,
    22,
    17,
    19,
    26,
    30,
    20,
    15,
    21,
    11,
    8,
    8,
    19,
    5,
    8,
    8,
    11,
    11,
    8,
    3,
    9,
    5,
    4,
    7,
    3,
    6,
    3,
    5,
    4,
    5,
    6,
)


@lru_cache(maxsize=1)
def database():
    verses = {}
    for line in Path("q.txt").read_text().splitlines():
        if line[:1].isdigit():
            a, b, c = line.split("|", 2)
            verses[int(a), int(b)] = c
    if len(verses) != 6236:
        raise ValueError()
    names = ALIASES.copy()
    for node in ET.parse("meta.xml").iter("sura"):
        for key in ("tname", "name"):
            title = node.attrib[key].casefold()
            for variant in (title, title.split("-", 1)[-1], title.removeprefix("ال")):
                names[variant] = int(node.attrib["index"])
    return verses, names


def letters(text):
    return "".join(
        c
        for c in ud.normalize("NFKC", text).replace("ٱ", "ا")
        if "ء" <= c <= "ي" and c != "ـ"
    )


def check(text):
    try:
        v, names = database()
    except (OSError, ValueError, ET.ParseError):
        return ["База Tanzil недоступна. Сверка не выполнена."]
    out = []
    pattern = r"(?<!\w)(\d{1,3}(?=\s*:)|[^\W\d_][\w-]{1,24})(?:\s+сураси)?\s*[:,،]\s*(\d{1,3})(?:\s*[-–—]\s*(\d{1,3}))?(?!\d)"
    for m in re.finditer(pattern, text):
        title = m[1].casefold().removeprefix("аль-")
        n = int(title) if title.isdecimal() else names.get(title)
        start, end = int(m[2]), int(m[3] or m[2])
        if (n, start) not in v or (n, end) not in v or not 0 <= end - start <= 15:
            continue
        ref = letters(" ".join(v[n, i] for i in range(start, end + 1)))
        snippets = [
            letters(b) for b in text[max(0, m.start() - 2500) : m.start()].split("\n\n")
        ]
        q = next((x for x in reversed(snippets) if len(x) >= 6), "")
        result = "рядом нет читаемой цитаты"
        if q:
            result = "проверь вручную"
            if q == ref:
                result = "совпали буквы"
            elif len(q) >= 12 and q in ref:
                result = "совпал фрагмент"
        out.append(
            f"Возможная ссылка {n}:{start}{'–' + str(end) if end != start else ''} · {result} · https://tanzil.net/#{n}:{start}"
        )
        if len(out) == 30:
            break
    return out


# Only annotate explicit citations. Never use verse similarity to infer a number.
_CITE = re.compile(
    r"(?P<open>\([ \t]*)?(?<![\w-])(?P<name>[^\W\d_][\w’‘ʻʼ'-]{1,28})"
    r"(?P<label>[ \t]+(?:сураси(?:нинг)?|surasi(?:ning)?))?"
    r"(?:[ \t]*[,،:][ \t]*|(?<=нинг)[ \t]+|(?<=ning)[ \t]+)"
    r"(?P<start>\d{1,3})(?:[ \t]*[-–—][ \t]*(?P<end>\d{1,3}))?"
    r"(?!\d)(?P<suffix>[ \t]*[-–]?[ \t]*(?:оят|oyat)\w*)?"
    r"(?![\w–—-])(?P<close>[ \t]*\))?",
    re.I,
)


def number_references(text):
    try:
        _, names = database()
    except (OSError, ValueError, ET.ParseError):
        names = ALIASES

    def add(m):
        original = m[0]
        if not (m["open"] and m["close"] or m["label"] and m["suffix"]):
            return original
        if re.match(
            r"[ \t]*(?:\[\d+:|[-–—]\s*\d|,\s*\d)", text[m.end() : m.end() + 24]
        ):
            return original
        name = m["name"].casefold().removeprefix("аль-").removeprefix("ал-")
        n = names.get(name)
        first = int(m["start"])
        last = int(m["end"] or first)
        if not n or not 1 <= first <= last <= LIMITS[n]:
            return original
        span = f"{first}–{last}" if m["end"] else str(first)
        return original + f" [{n}:{span}]"

    return _CITE.sub(add, text)
