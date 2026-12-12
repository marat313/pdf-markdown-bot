"""Conservative layout recovery for mixed-script, single-column books."""

import re, base64, html
import pymupdf as pdf


def space(s):
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"ﷺ\s+(нинг|дан|га|ни|лар)\b", r"ﷺ\1", s)
    return re.sub(r"ﷺ(?=[а-яёқғўҳ])(?!(?:нинг|дан|га|ни|лар)\b)", "ﷺ ", s)


def join(a, b):
    if a.endswith("\xad"):
        return a[:-1] + b
    return a + ("" if a.endswith("-") else " ") + b


def reconstruct(page, number, assets, force=False):
    lines = []
    flags = pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES
    known = False
    for b in page.get_text("dict", flags=flags)["blocks"]:
        for line in b.get("lines", []):
            spans = line["spans"]
            if not spans:
                continue
            s = space("".join(x["text"] for x in spans))
            if not s:
                continue
            lead = max(spans, key=lambda x: len(x["text"]))
            font = lead["font"]
            box = pdf.Rect(line["bbox"])
            y = lead["origin"][1]
            size = lead["size"]
            if font == "Metro" and (
                y < page.rect.height * 0.08 or y > page.rect.height * 0.92
            ):
                continue
            if "LitBook" in font:
                known = True
            arabic = len(re.findall(r"[\u0600-\u06ff\ufe70-\ufefc]", s))
            broken = len(re.findall(r"[\ufffd-\uffff\ue000-\uf8ff]", s))
            special = (
                font.startswith(("SchNew", "Scheherazade"))
                and size >= 14
                and (broken or force or re.search(r"[\u0370-\u05ff]", s))
            )
            image = (
                special
                or not re.search("[А-Яа-яЁёҲҳЎўҒғҚқ]{2}", s)
                and (special or (arabic and (broken or force)) or broken > 3)
            )
            kind = (
                "image"
                if image
                else "head"
                if font.startswith("BricCond") or (size >= 18 and not arabic)
                else "text"
            )
            lines.append((y, kind, box, s, size))
    if known:
        for index, (y, k, box, s, size) in enumerate(lines):
            if (
                k == "text"
                and re.search(r"[\u0600-\u06ff]", s)
                and not re.search("[а-яА-Я]", s)
                and size >= 14
            ):
                lines[index] = (y, "image", box, s, size)
    if not lines or not (known or any(x[1] == "image" for x in lines)):
        return None
    groups = []
    for y, k, box, s, size in sorted(lines, key=lambda l: l[0]):
        if (
            groups
            and groups[-1][0] == k
            and y - groups[-1][2] <= size * (2.5 if k == "image" else 1.94)
        ):
            g = groups[-1]
            g[1] |= box
            g[2] = y
            g[3] = join(g[3], s)
        else:
            groups.append([k, box, y, s])
    result = []
    for j, (k, box, y, s) in enumerate(groups):
        if k == "image":
            label = f"p{number}-{j}"
            clip = (box * page.rotation_matrix + (-6, -2, 6, 2)) & page.rect
            scale = min(3, 2400 / max(clip.width, clip.height, 1))
            if not clip.is_empty and sum(map(len, assets.values())) < 15500000:
                pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), clip=clip)
                assets[label] = pix.tobytes("png")
                result.append(f"![Арабский фрагмент · {number}][{label}]")
            else:
                result.append(f"〔PDF · {number}〕")
        elif k == "head":
            result.append("## " + s)
        else:
            result.append(s)
    return "\n\n".join(result)


def mime(value):
    return "image/jpeg" if value.startswith(b"\\xff\\xd8") else "image/png"


def embed(text, assets):
    return (
        text
        + "\n\n"
        + "\n".join(
            "["
            + key
            + "]: data:"
            + mime(value)
            + ";base64,"
            + base64.b64encode(value).decode()
            for key, value in assets.items()
        )
        + "\n"
    )


def reader(parts, assets, title="PdfScan"):
    toc = []
    body = []
    for number, s in parts:
        body.append(
            f'<section id="p{number}"><a class="folio" href="#toc">↑ &nbsp; {number}</a>'
        )
        for item in s.split("\n\n"):
            item = item.strip()
            if not item:
                continue
            match = re.fullmatch(r"!\[.*?\]\[(p\d+-\d+)\]", item)
            if match and match[1] in assets:
                data = base64.b64encode(assets[match[1]]).decode()
                body.append(
                    f'<figure><img alt="PDF {number}" src="data:{mime(assets[match[1]])};base64,{data}"></figure>'
                )
                continue
            cleaned = html.escape(item.replace("**", ""))
            if cleaned.startswith("#"):
                name = cleaned.lstrip("# ")
                toc.append(
                    f'<li><a href="#h{len(toc)}">{name}</a> <small>{number}</small></li>'
                )
                body.append(f'<h2 id="h{len(toc) - 1}">{name}</h2>')
            else:
                body.append('<p dir="auto">' + cleaned.replace("\n", "<br>") + "</p>")
        body.append("</section>")
    return (
        """<!doctype html><html lang="uz-Cyrl"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>"""
        + html.escape(title)
        + """</title><style>
body{background:#fcf9f1;color:#25221e;max-width:39em;margin:auto;padding:1.15em;font:19px/1.65 Georgia,serif;overflow-wrap:anywhere}
h1,h2{line-height:1.24;color:#833515}h2{font-size:1.38em;margin:1.4em 0 .7em}
figure{text-align:center;margin:1em 0}img{max-width:100%;height:auto;max-height:80vh}
a,summary,small{color:#22655d}li{margin:.5em 0}summary{cursor:pointer;font:bold 1em system-ui}
section{border-top:1px solid #ccc6b5;padding-top:.45em;margin-top:1.5em}
.folio{font:.75em system-ui;float:right;margin-left:1em;text-decoration:none}
@media(prefers-color-scheme:dark){body{background:#1b201f;color:#f5eee4}h1,h2{color:#f3be86}a,summary,small{color:#9edfd1}}
</style><body><h1>"""
        + html.escape(title)
        + '</h1><details id="toc"><summary>Мундарижа</summary><ol>'
        + "".join(toc)
        + "</ol></details>"
        + "".join(body)
        + "</body></html>"
    ).encode()
