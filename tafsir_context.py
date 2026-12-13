"""Resolve verse headings from an explicit tafsir title and declared range.

No book title is hardcoded. Context is only used for standalone ordered verse
headings, not numbers in prose, footnotes or other Quran references.
"""
import re
import citations
import quran_verify

TITLE = re.compile(r"(?im)(?P<name>[\w’‘ʻʼ'‑–-]+)[ \t]+(?:surasining|surasi|сурасининг|сураси)[ \t]+(?:tafsiri|тафсири)\b")
RANGE = re.compile(r"(?i)\(?\s*(\d{1,3})\s*[-‑–—]\s*(\d{1,3})\s*[-‑– ]?\s*(?:oyatlar|оятлар|verses|аяты)\b")
PAGE = re.compile(r"<!-- PdfScan source page: (\d+) -->")
HEAD = re.compile(r"(?im)^[ \t]*(?:#{1,6}[ \t]+)?(?:\*\*)?(\d{1,3})[ \t]*[-‑– ]?[ \t]*(?:oyat|оят|аят|ayet|verse)(?:\*\*)?[ \t]*$")


def scope(text, names, limits):
    pages = list(PAGE.finditer(text[:30000]))
    intro = text[:pages[4].start()] if len(pages)>4 else text[:6000]
    index = citations.lookup(tuple(names.items()))
    found = set()
    for m in TITLE.finditer(intro):
        n = index.get(citations.key(m["name"]))
        r = RANGE.search(intro[m.end():m.end()+220])
        if n and r:
            a,b = map(int,r.groups())
            if 1 <= a < b <= limits[n]:
                found.add((n,a,b))
    return next(iter(found)) if len(found)==1 else None


def label(text, verses, names, limits):
    context = scope(text,names,limits)
    if not context:
        return text
    n,a,b = context
    headings = list(HEAD.finditer(text))
    candidates = []
    previous = a-1
    for m in headings:
        i = int(m[1])
        if not a <= i <= b or i <= previous or (n,i) not in verses:
            continue
        after = text[m.end():m.end()+2500]
        stop = re.search(r"(?m)^\s*(?:<!-- PdfScan source page:|#{1,6}[ \t])",after)
        if stop:
            after = after[:stop.start()]
        if re.search(r"\[\d+:\d+\]|Коран\s+\d+:\d+",after[:180]):
            continue
        end = 0
        # The first Arabic block or an explicitly unreadable image may follow
        # the heading. Do not scan later commentary for an unrelated quote.
        for line in re.finditer(r"[^\n]+", after):
            value=line[0].strip()
            if value.startswith("<!-- PdfScan OCR candidate:"):
                end=line.end()
                continue
            if len(quran_verify.key(value))>=6 or value.startswith("> Изображение на стр. PDF"):
                end=line.end()
            else:
                break
        if not end:
            continue
        candidates.append((m.end()+end,n,i))
        previous=i
    # A single isolated numbered heading is insufficient document evidence.
    if len(candidates)<2:
        return text
    for offset,n,i in reversed(candidates):
        text=text[:offset]+f"\n\nСсылка по заглавию и разделу тафсира: Коран {n}:{i}\n"+text[offset:]
    return text
