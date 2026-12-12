"""Local reference checks only. The original quotation is never edited."""

import re, unicodedata as ud
from pathlib import Path
from functools import lru_cache
import xml.etree.ElementTree as ET


@lru_cache(maxsize=1)
def database():
    verses = {}
    for line in Path("q.txt").read_text().splitlines():
        if line[:1].isdigit():
            a, b, c = line.split("|", 2)
            verses[int(a), int(b)] = c
    if len(verses) != 6236:
        raise ValueError()
    names = {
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
