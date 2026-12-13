"""Conservative, font-independent layout for ordinary book pages.

Complex layouts, uncertain encodings and embedded images are delegated to the
existing specialist readers. Decisions are based on relative typography and
coordinates, not on the name of a book or the name of a font.
"""
import re
import statistics
from collections import Counter
import pymupdf as pdf

AR = re.compile(r"[\u0621-\u064a\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufefc]")
BAD = re.compile(r"[\ufffd-\uffff\ue000-\uf8ff□]")
NUM = re.compile(r"^\s*[-–—]?\s*\d{1,5}\s*[-–—]?\s*$")


def rows(page):
    data = page.get_text("dict", flags=pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES)
    out = []
    for block in data["blocks"]:
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if s["text"].strip()]
            if not spans:
                continue
            text = "".join(s["text"] for s in line["spans"]).strip()
            lead = max(spans, key=lambda s: len(s["text"]))
            out.append(dict(text=text, box=pdf.Rect(line["bbox"]),
                            size=float(lead["size"]), spans=spans,
                            direction=line.get("dir", (1, 0)),
                            italic=all(s["flags"] & 2 for s in spans),
                            bold=all(s["flags"] & 16 for s in spans)))
    return out


def edge_key(row, rect):
    b = row["box"]
    side = "top" if b.y1 <= rect.y0 + rect.height * .10 else (
        "bottom" if b.y0 >= rect.y1 - rect.height * .10 else "")
    text = row["text"]
    if not side or len(text) > 100 or AR.search(text):
        return None
    if NUM.fullmatch(text):
        key = "#"
    else:
        key = re.sub(r"\s+", " ", text.casefold()).strip()
        # Running titles may contain a changing printed page number.
        key = re.sub(r"(^\d{1,5}\s+|\s+\d{1,5}$)", " # ", key).strip()
        if len(key) < 3:
            return None
    return side, key


def recurring_edges(doc, indices):
    # Spread the sample through the book; do not assume the first chapter's
    # running title also applies to the last chapter.
    n = len(indices)
    if n < 3:
        return set()
    sample = sorted({indices[round(i * (n - 1) / max(1, min(n, 32) - 1))]
                     for i in range(min(n, 32))})
    counts = Counter()
    for i in sample:
        page = doc[i]
        counts.update({key for row in rows(page)
                       if (key := edge_key(row, page.rect))})
    return {key for key, count in counts.items() if count >= max(3, len(sample) * .30)}


def complex_geometry(page, items):
    if page.rotation or any(abs(r["direction"][1]) > .05 for r in items):
        return True
    # Side-by-side text columns and table cells must use the complex reader.
    for i, a in enumerate(items):
        x = a["box"]
        for b in items[i + 1:]:
            y = b["box"]
            if y.y0 > x.y1:
                break
            overlap = min(x.y1, y.y1) - max(x.y0, y.y0)
            gap = max(x.x0, y.x0) - min(x.x1, y.x1)
            if overlap > min(x.height, y.height) * .45 and gap > max(18, a["size"] * 1.5):
                return True
    # Embedded text images need region OCR, not silent removal.
    for img in page.get_image_info():
        b = pdf.Rect(img["bbox"])
        if b.width >= 35 and b.height >= 8:
            return True
    # Actual ruled tables are delegated even when a row is extracted as one line.
    h = v = 0
    for drawing in page.get_drawings():
        rect = drawing.get("rect")
        if rect and (rect.y1 < page.rect.height * .10 or rect.y0 > page.rect.height * .90):
            continue
        for item in drawing["items"]:
            if item[0] == "l":
                a, b = item[1:]
                h += abs(a.y - b.y) < 1 and abs(a.x - b.x) > 30
                v += abs(a.x - b.x) < 1 and abs(a.y - b.y) > 15
            elif item[0] == "re":
                box = item[1]
                if box.width > 30 and box.height > 15:
                    h += 2
                    v += 2
        if h >= 3 and v >= 3:
            return True
    return False


def style(text, italic, bold):
    if not text:
        return text
    # Preserve native Arabic characters and verse markers without putting
    # emphasis delimiters inside the citation.
    if AR.search(text):
        return text
    marker = "***" if italic and bold else "**" if bold else "*" if italic else ""
    return marker + text + marker if marker else text


def render(page, repeated, suspicious):
    items = sorted(rows(page), key=lambda r: (r["box"].y0, r["box"].x0))
    if not items:
        return None
    items = [r for r in items if edge_key(r, page.rect) not in repeated]
    if not items or complex_geometry(page, items):
        return None
    if any(BAD.search(r["text"]) or
           (AR.search(r["text"]) and (suspicious(r["text"]) or re.search(r"[\ufb50-\ufdff\ufe70-\ufefc]", r["text"]))) for r in items):
        return None
    # Use a character-weighted typical font size rather than a fixed point size.
    sizes = Counter()
    for row in items:
        sizes[round(row["size"], 1)] += min(len(row["text"]), 200)
    typical = sizes.most_common(1)[0][0]
    groups = []
    for r in items:
        t = r["text"]
        b = r["box"]
        arabic = bool(AR.search(t))
        heading = (not arabic and len(t) <= 100 and len(t.split()) <= 14
                   and not re.search(r"[.!?;]$", t)
                   and (r["size"] >= typical * 1.35 or
                        (r["bold"] and r["size"] >= typical * 1.12)))
        if groups:
            last = groups[-1]
            prev = last["row"]
            gap = b.y0 - prev["box"].y1
            same_style = (r["italic"], r["bold"]) == (prev["italic"], prev["bold"])
            same_size = abs(r["size"] - prev["size"]) <= max(.5, typical * .1)
            indent = b.x0 - prev["box"].x0
            is_list = bool(re.match(r"^(?:\d+[.)]\s|[-•]\s)", t))
            prev_list = last["list"]
            if (not heading and not last["heading"] and not is_list and not prev_list
                    and not arabic and not last["arabic"] and same_style and same_size
                    and -r["size"] * .35 <= gap <= r["size"] * .8
                    and abs(indent) <= max(4, typical * .5)
                    and not re.search(r"[.!?…»]\s*$", last["text"])):
                # Preserve actual hyphens; remove only Unicode soft hyphens.
                last["text"] = (last["text"][:-1] + t if last["text"].endswith("\u00ad")
                                else last["text"] + " " + t)
                last["row"] = r
                continue
            if (arabic and last["arabic"] and not heading and
                    -r["size"] * .35 <= gap <= r["size"] * .8):
                last["text"] += "\n" + t
                last["row"] = r
                continue
        groups.append(dict(text=t, row=r, heading=heading, arabic=arabic,
                           list=bool(re.match(r"^(?:\d+[.)]\s|[-•]\s)", t))))
    return "\n\n".join(("## " + g["text"]) if g["heading"] else
                       style(g["text"], g["row"]["italic"], g["row"]["bold"])
                       for g in groups)
