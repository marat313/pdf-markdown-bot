"""Conservative document-level repair, independent of book titles/fonts.

Physical page comments are retained for audit. Word content is not guessed.
"""
import re
import math
from collections import Counter, defaultdict
from bisect import bisect_left, bisect_right
import arabic_quality

MARK = r"<!-- PdfScan source page: (\d+) -->"
AR = re.compile(r"[\u0600-\u06ff\ufb50-\ufdff\ufe70-\ufefc]")
LET = re.compile(r"[^\W\d_]", re.UNICODE)
NUMBER = re.compile(r"^\s*[-–—]?\s*(\d{1,5})\s*[-–—]?\s*$")
EDGE_NUM = re.compile(r"^(?:(\d{1,5})\s+(.+)|(.+?)\s+(\d{1,5}))$")
SPECIAL = re.compile(r"^(?:[#>|*+\-_=]|\d+[.)]\s|\[\^?\d+\]|<!--|[¹²³⁴⁵⁶⁷⁸⁹])")
FOOT = re.compile(r"^(?:\d{1,3}\s*[-.)]\s+|(?:примечание|сноска|footnote|izoh|изоҳ)\b)", re.I)


def plain(s):
    return bool(s and not SPECIAL.match(s) and not FOOT.match(s) and not AR.search(s.replace("ﷺ", "").replace("ﷻ", ""))
                and LET.search(s) and not re.search(r"\[\d+:\d+|https?://|⟦Q", s))


def edge_entries(body):
    lines = body.splitlines()
    positions = [i for i, x in enumerate(lines) if x.strip()]
    if len(positions) < 5:
        return []
    return [(side, i, lines[i].strip()) for side, ix in
            (("top", positions[:2]), ("bottom", positions[-2:])) for i in ix]


def edge_key(s):
    if (not plain(s) or not 4 <= len(s) <= 80 or len(s.split()) > 8
            or re.search(r"[!?;:»”]|(?<!\.)\.(?!\.)", s.removesuffix("…"))) :
        return ""
    return re.sub(r"\s+", " ", s.casefold()).strip()


def clean_parts(parts):
    """Learn printed numbering offsets and repeated titles from this document.

    Only boundary lines on long enough pages qualify. Preserve Arabic, numbered
    headings and footnotes; never remove a number embedded in ordinary prose.
    """
    offsets = Counter()
    titles = Counter()
    local = defaultdict(list)
    for i, body in parts:
        seen_offsets, seen_titles = set(), set()
        for side, _, s in edge_entries(body):
            m = NUMBER.fullmatch(s)
            combined = EDGE_NUM.fullmatch(s)
            if m:
                seen_offsets.add((side, int(m[1])-(i+1)))
            elif combined:
                value = combined[2] or combined[3]
                if key := edge_key(value):
                    seen_titles.add((side, key))
                    seen_offsets.add((side, int(combined[1] or combined[4])-(i+1)))
            elif key := edge_key(s):
                seen_titles.add((side, key))
        offsets.update(seen_offsets)
        titles.update(seen_titles)
        # A running chapter title may alternate with the book title.
        # Learn local repeats only at the first/last nonempty line.
        entries = edge_entries(body)
        for side in ("top", "bottom"):
            group = [s for edge, _, s in entries if edge == side]
            if not group:
                continue
            # Learn local title variants with or without a printed number.
            for value in group:
                combined = EDGE_NUM.fullmatch(value)
                if combined:
                    value = combined[2] or combined[3]
                if k := edge_key(value):
                    local[side, k].append(i)
    for key, indices in local.items():
        local[key] = sorted(set(indices))
    threshold = max(4, math.ceil(len(parts)*.18))
    valid_offsets = {k for k, n in offsets.items() if n >= threshold}
    valid_titles = {k for k, n in titles.items() if n >= threshold}
    def local_repeat(side, key, page):
        indices = local.get((side, key), ())
        return (page in indices and bisect_right(indices, page+12) - bisect_left(indices, page-12) >= 3)

    removed = 0
    out = []
    for i, body in parts:
        lines = body.splitlines()
        drop = set()
        for side, j, s in edge_entries(body):
            m = NUMBER.fullmatch(s)
            combined = EDGE_NUM.fullmatch(s)
            if m and (side, int(m[1])-(i+1)) in valid_offsets:
                # A solitary verse/footnote number adjacent to Arabic is not a margin.
                near = [x.strip() for x in lines[max(0,j-2):j]+lines[j+1:j+3] if x.strip()]
                if near and not any(arabic_quality.dominant(x) or re.search(r"[۝﴿﴾]", x) for x in near) and not any(FOOT.match(x) for x in near):
                    drop.add(j)
            elif combined:
                value = combined[2] or combined[3]
                if (((side, edge_key(value)) in valid_titles or local_repeat(side, edge_key(value), i)) and
                    (side, int(combined[1] or combined[4])-(i+1)) in valid_offsets):
                    drop.add(j)
            elif (side, edge_key(s)) in valid_titles or local_repeat(side, edge_key(s), i):
                drop.add(j)
        # Never empty a page; page coordinates remain available for source review.
        if len([j for j,x in enumerate(lines) if x.strip() and j not in drop]) < 3:
            drop.clear()
        removed += len(drop)
        body = "\n".join(x for j,x in enumerate(lines) if j not in drop)
        body, joined = join_single_words(body)
        out.append((i, format_numbered_sections(normalize_prose_spaces(body)).strip()))
    return out, removed


def join_single_words(body):
    """Join obvious OCR line fragments, not lists, headings or Arabic."""
    lines = body.splitlines()
    result = []
    joined = 0
    i = 0
    while i < len(lines):
        j = i
        while j < len(lines):
            s = lines[j].strip()
            if not (plain(s) and len(s.split()) == 1 and len(s) <= 32
                    and not re.search(r"[.!?;:»]$", s)
                    and (j == i or s[0].islower())):
                break
            j += 1
        if j-i >= 3 and j < len(lines) and plain(lines[j].strip()) and lines[j].strip()[0].islower():
            result.append(" ".join(x.strip() for x in lines[i:j+1]))
            joined += j-i
            i = j+1
        else:
            result.append(lines[i])
            i += 1
    return "\n".join(result), joined


def merge_boundaries(text):
    """Join clear continuations AFTER citation/page analysis.

    Put the source-page comment inline, so Markdown does not break the
    paragraph. Do not cross absent pages, headings, lists, quotes or footnotes.
    """
    # Only the main book, not the service report.
    body, sep, appendix = text.partition("<!-- PdfScan:verification-v1 -->")
    pieces = re.split(MARK, body)
    if len(pieces) < 5:
        return text, 0
    output = pieces[0] + f"<!-- PdfScan source page: {pieces[1]} -->" + pieces[2]
    count = 0
    prev = int(pieces[1])
    for k in range(3,len(pieces),2):
        n = int(pieces[k])
        nxt = pieces[k+1]
        left = output.rstrip().rsplit("\n",1)[-1].strip()
        right = nxt.lstrip().split("\n",1)[0].strip()
        # A short last line is often a title, isolated label or verse number.
        # Lowercase next line and an unfinished plain clause are strong evidence.
        if (n == prev+1 and plain(left) and plain(right)
                and len(left.split()) >= 4 and len(left) >= 24
                and right[0].islower() and right[0].isalpha()
                and re.search(r"[^\W\d_]$|[,;\-\u00ad]$", left)
                and not re.search(r"[:.!?…»”)]$", left)
                and not re.match(r"\d", right)):
            marker = f"<!-- PdfScan source page: {n} -->"
            if left.endswith(("-", "\u00ad")):
                output = output.rstrip().removesuffix("\u00ad") + marker + nxt.lstrip()
            else:
                output = output.rstrip() + " " + marker + " " + nxt.lstrip()
            count += 1
        else:
            output += f"<!-- PdfScan source page: {n} -->" + nxt
        prev = n
    return output + sep + appendix, count


def normalize_prose_spaces(body):
    """Collapse layout justification spaces, not Markdown tables or Arabic."""
    out = []
    fenced = False
    for line in body.splitlines():
        stripped = line.lstrip()
        if stripped.startswith(("~~~", "\x60\x60\x60")):
            fenced = not fenced
        if (not fenced and len(stripped) >= 12 and not AR.search(line)
                and LET.search(line) and not stripped.startswith(("#", "|", ">", "<!--"))
                and not line.startswith(("    ", "\t")) and "|" not in line
                and not re.search(r"https?://|\]\(", line)):
            # Leave leading indentation and Markdown's trailing hard-break alone.
            line = re.sub(r"(?<=\S)[ \t\u00a0]{2,}(?=\S)", " ", line)
        out.append(line)
    return "\n".join(out)


def format_numbered_sections(body):
    """Promote explicitly numbered lessons/benefits/chapters, not verse or footnote numbers."""
    heading=re.compile(r"(?i)^\s*(?:\*\*)?\d{1,4}\s*[-‑–. ]\s*(?:foyda|фойда|dars|дарс|bob|боб|fasl|фасл|lesson|chapter|глава|урок)(?:\*\*)?\s*$")
    lines=body.splitlines()
    out=[]
    for line in lines:
        if heading.fullmatch(line):
            out.extend(("", "### "+line.strip().strip("*"), ""))
        else:
            out.append(line)
    return "\n".join(out)
