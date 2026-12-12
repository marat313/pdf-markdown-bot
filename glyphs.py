"""Decode visual glyph runs of two legacy Arabic PDF font subsets."""

import re
import unicodedata

# Indexes of contextual forms in these subsets, not Unicode code points.
OLD = {
    531: "ؤ",
    549: "د",
    550: "ذ",
    564: "ر",
    565: "ز",
    590: "ي",
    603: "ى",
    609: "ب",
    610: "ت",
    678: "ف",
    692: "ق",
    696: "ك",
    717: "ل",
    724: "م",
    732: "ن",
    744: "ه",
    748: "ة",
    755: "ئ",
    756: "ي",
    775: "ب",
    776: "ت",
    777: "ث",
    797: "ج",
    798: "ح",
    799: "خ",
    815: "س",
    816: "ش",
    826: "ص",
    832: "ط",
    833: "ظ",
    836: "ع",
    837: "غ",
    844: "ف",
    857: "ق",
    861: "ك",
    882: "ل",
    889: "م",
    893: "ن",
    905: "ه",
    913: "ي",
    932: "ب",
    933: "ت",
    954: "ج",
    955: "ح",
    956: "خ",
    972: "س",
    973: "ش",
    983: "ص",
    984: "ض",
    989: "ط",
    990: "ظ",
    993: "ع",
    994: "غ",
    1001: "ف",
    1014: "ق",
    1018: "ك",
    1039: "ل",
    1046: "م",
    1050: "ن",
    1062: "ه",
    1086: "\u0653",
    1308: "ٌّ",
    1310: "ٍّ",
    1311: "َّ",
    1312: "ُّ",
    1315: "ِّ",
    1316: "َٔ",
    1317: "ُٔ",
    1330: "ل",
    1341: "ا",
    1348: "ل",
    1359: "ا",
}
NEW = {
    1315: "",
    242: "ا",
    243: "ا",
    930: "ل@",
    931: "ل@",
    1191: "ؤ",
    1229: "ئ",
    1230: "ئ",
    1335: "ٔ",
    1336: "ٕ",
    1353: "ٓ",
    1665: "َٔ",
    1666: "ُٔ",
    1673: "ٍّ",
    1674: "َّ",
    1675: "ُّ",
    1678: "ِّ",
    1762: "",
}
FONTS = {"Scheherazade-Bold": (OLD, 3), "SchNew": (NEW, 1)}


def decode(trace, box):
    rows = []
    last_x = last_y = 0.0
    right = None
    # Reject remapped subsets instead of silently assigning unrelated letters.
    anchors = {
        "SchNew": {1: " ", 1342: "َ", 1349: "ْ", 1176: "و"},
        "Scheherazade-Bold": {3: " ", 273: "ا", 1075: "َ", 1082: "ْ"},
    }
    matched = set()
    for span in trace:
        if span["font"] not in FONTS or span["size"] < 14:
            continue
        mapping, space = FONTS[span["font"]]
        for u, g, (x, y), bounds in span["chars"]:
            if g < 0 or not (box.y0 - 2 <= y <= box.y1 + 2):
                continue
            anchor = anchors[span["font"]].get(g)
            if anchor:
                if chr(u) != anchor:
                    return None
                matched.add((span["font"], g))
            if (u == 32) != (g == space):
                return None
            if not rows or x < last_x - 18 or abs(y - last_y) > 18:
                rows.append([[]])
                right = None
            if bounds[2] - x > 0.5:
                # A missing space in justified SchNew separates logical runs.
                if mapping is NEW and right is not None and x - right > 2.5:
                    run = rows[-1][-1]
                    split = len(run)
                    while split and (
                        not run[split - 1] or unicodedata.combining(run[split - 1][0])
                    ):
                        split -= 1
                    rows[-1].append(run[split:])
                    del run[split:]
                right = bounds[2]
            rows[-1][-1].append(mapping.get(g, chr(u)))
            last_x, last_y = x, y
    if not rows or len(matched) < 2:
        return None
    text = " ".join("".join(reversed(row)).strip() for line in rows for row in line)
    # Numbers run left-to-right even in a visual right-to-left line.
    text = re.sub(r"\d{2,}", lambda m: m[0][::-1], text)
    # Laam-alif ligatures carry the vowel of the laam.
    text = re.sub("ل@([َُِّْ]*)", r"ل\1ا", text)
    text = unicodedata.normalize("NFC", text)
    if re.search(r"[^\u0600-\u06ff 0-9﴿﴾«»]", text):
        return None
    return text.strip()
