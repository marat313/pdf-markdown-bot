import re, io, zipfile, uuid
import pymupdf as pdf
from markdown_it import MarkdownIt
from bs4 import BeautifulSoup
from docx import Document
from docx.oxml import OxmlElement
from PIL import Image, ImageOps
from vision import ocr
from xml.etree import ElementTree as ET

MAX = 44000000


def archive(items):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, value in items:
            z.writestr(name, value)
            if buf.tell() > MAX:
                raise ValueError("Архив слишком большой. Выбери меньше страниц.")
    return buf.getvalue()


def upload_text(data, ext):
    if ext in ("txt", "md"):
        return data.decode("utf-8-sig")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if (
            len(z.infolist()) > 3000
            or sum(f.file_size for f in z.infolist()) > 60000000
        ):
            raise ValueError("Слишком большой архив.")
        if ext == "docx":
            from docx.text.paragraph import Paragraph

            out = []
            for block in Document(io.BytesIO(data)).iter_inner_content():
                if isinstance(block, Paragraph):
                    h = re.match(r"Heading ([1-6])", block.style.name)
                    out.append(("#" * int(h[1]) + " " if h else "") + block.text)
                else:
                    rows = [
                        "| "
                        + " | ".join(c.text.replace("|", "\\|") for c in r.cells)
                        + " |"
                        for r in block.rows
                    ]
                    if rows:
                        rows.insert(1, "|" + "---|" * len(block.columns))
                    out.append("\n".join(rows))
            return "\n\n".join(out)
        from urllib.parse import unquote
        import posixpath

        root = (
            ET.fromstring(z.read("META-INF/container.xml"))
            .find(".//{*}rootfile")
            .get("full-path")
        )
        pkg = ET.fromstring(z.read(root))
        items = {i.get("id"): i.get("href") for i in pkg.iterfind(".//{*}item")}
        chunks = []
        for i in pkg.iterfind(".//{*}itemref"):
            href = unquote(items[i.get("idref")].split("#")[0])
            src = z.read(
                posixpath.normpath(posixpath.join(posixpath.dirname(root), href))
            )
            soup = BeautifulSoup(src, "html.parser", from_encoding="utf-8")
            lines = []
            for t in soup.find_all(
                ["h1", "h2", "h3", "h4", "h5", "h6", "li", "p", "pre", "td"]
            ):
                if t.find_parent(["li", "td"]):
                    continue
                prefix = (
                    "#" * int(t.name[1]) + " "
                    if t.name.startswith("h")
                    else "- "
                    if t.name == "li"
                    else ""
                )
                lines.append(prefix + t.get_text().strip())
            chunks.append("\n\n".join(lines) or soup.get_text("\n"))
        return "\n\n".join(chunks)


def photo(data):
    with Image.open(io.BytesIO(data)) as im:
        if im.width * im.height > 22000000:
            raise ValueError("Уменьши фото до 22 Мп.")
        im = ImageOps.exif_transpose(im)
        im.thumbnail((3300, 3300))
        buf = io.BytesIO()
        im.convert("RGB").save(buf, "PDF", resolution=210)
        return buf.getvalue()


def export(text, fmt):
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    if fmt == "md":
        return text.encode("utf-8-sig")
    text = re.sub(r"<!-- page \d+ -->", "", text)
    renderer = (
        MarkdownIt("commonmark", {"html": False, "xhtmlOut": True, "maxNesting": 20})
        .enable("table")
        .disable("image")
    )
    body = renderer.render(text)
    soup = BeautifulSoup(body, "html.parser")
    if fmt == "txt":
        return soup.get_text().encode("utf-8-sig")
    if fmt == "docx":
        doc = Document()
        for tag in soup.find_all(recursive=False):
            if not tag.name:
                continue
            val = tag.get_text()
            if tag.name == "table":
                rows = tag.find_all("tr")
                if rows:
                    tbl = doc.add_table(
                        rows=0,
                        cols=max(len(row.find_all(["td", "th"])) for row in rows),
                    )
                    tbl.style = "Table Grid"
                    for row in rows:
                        for cell, src in zip(
                            tbl.add_row().cells, row.find_all(["td", "th"])
                        ):
                            cell.text = src.get_text()
                continue
            if re.fullmatch("h[1-6]", tag.name):
                p = doc.add_heading(val, int(tag.name[1]))
            else:
                p = doc.add_paragraph(val)
            if re.match(r"\s*[ء-ي]", val):
                p._p.get_or_add_pPr().append(OxmlElement("w:bidi"))
        buf = io.BytesIO()
        doc.save(buf)
        return buf.getvalue()
    body = re.sub(r"<(p|h[1-6])>(?=[\s]*[ء-ي])", r'<\1 dir="rtl">', body)
    css = "body{max-width:44em;margin:auto;padding:1em;font:1.1em/1.6 sans-serif}table,td,th{border:1px solid #999;border-collapse:collapse}pre{white-space:pre-wrap}"
    if fmt == "html":
        return (
            '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><style>'
            + css
            + "</style>"
            + body
        ).encode()
    if fmt == "pdf":
        safe = re.sub(r"</?a(?:\s[^>]*)?>", "", body)
        story = pdf.Story(
            safe, user_css="body{font-size:11pt}pre{white-space:pre-wrap}"
        )
        buf = io.BytesIO()
        writer = pdf.DocumentWriter(buf)
        rect = pdf.paper_rect("a4")
        for _ in range(600):
            dev = writer.begin_page(rect)
            more, _ = story.place(rect + (36, 36, -36, -36))
            story.draw(dev)
            writer.end_page()
            if not more:
                break
        else:
            raise ValueError("Слишком много страниц для экспорта в PDF.")
        writer.close()
        return buf.getvalue()
    if fmt != "epub":
        raise ValueError("Неверный формат")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr(
            "META-INF/container.xml",
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        book_id = str(uuid.uuid4())
        z.writestr(
            "book.opf",
            f'<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>PdfScan</dc:title><dc:identifier id="id">urn:uuid:{book_id}</dc:identifier><dc:language>mul</dc:language></metadata><manifest><item id="b" href="book.xhtml" media-type="application/xhtml+xml"/><item id="n" href="toc.ncx" media-type="application/x-dtbncx+xml"/></manifest><spine toc="n"><itemref idref="b"/></spine></package>',
        )
        z.writestr(
            "book.xhtml",
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>PdfScan</title></head><body>'
            + body
            + "</body></html>",
            zipfile.ZIP_DEFLATED,
        )
        z.writestr(
            "toc.ncx",
            f'<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><head><meta name="dtb:uid" content="urn:uuid:{book_id}"/></head><docTitle><text>PdfScan</text></docTitle><navMap><navPoint id="b" playOrder="1"><navLabel><text>Книга</text></navLabel><content src="book.xhtml"/></navPoint></navMap></ncx>',
        )
    return buf.getvalue()


def selected(doc, indices, compress=False):
    with pdf.open() as out:
        for i in indices:
            out.insert_pdf(
                doc,
                from_page=i,
                to_page=i,
                links=False,
                widgets=False,
                final=int(i == indices[-1]),
            )
        return out.tobytes(garbage=3 if compress else 1, deflate=True, use_objstms=1)


def tools(doc, indices, op, lang, tick, size):
    if op in ("extract", "compress"):
        return "pdf", selected(doc, indices, op == "compress")
    if op == "search":
        with pdf.open() as out:
            for n, i in enumerate(indices):
                tick(n, len(indices))
                page = doc[i]
                if len(page.get_text().strip()) > 50:
                    out.insert_pdf(doc, from_page=i, to_page=i)
                else:
                    with pdf.open(
                        stream=ocr(page, lang, True, True), filetype="pdf"
                    ) as scan:
                        out.insert_pdf(scan)
            return "pdf", out.tobytes(garbage=1, deflate=True)

    def entries():
        seen = set()
        for n, i in enumerate(indices):
            tick(n, len(indices))
            if op == "split":
                if n % size == 0:
                    yield (
                        f"{i + 1}-{indices[min(n + size, len(indices)) - 1] + 1}.pdf",
                        selected(doc, indices[n : n + size]),
                    )
            elif op == "images":
                for image in doc[i].get_images():
                    x = image[0]
                    if x and x not in seen:
                        seen.add(x)
                        item = doc.extract_image(x)
                        if item:
                            yield f"{i + 1}-{x}." + item["ext"], item["image"]
            elif op == "tables":
                import csv

                page = doc[i]
                for j, table in enumerate(page.find_tables().tables):
                    buf = io.StringIO()
                    for row in table.extract():
                        csv.writer(buf).writerow(
                            [
                                ("'" + v if re.match(r"^\s*[=+@-]", v or "") else v)
                                for v in row
                            ]
                        )
                    yield f"{i + 1}-{j + 1}.csv", buf.getvalue().encode("utf-8-sig")

    result = archive(entries())
    if len(result) <= 22:
        raise ValueError("На выбранных страницах ничего не найдено.")
    return "zip", result
