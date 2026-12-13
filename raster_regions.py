"""Recover raster Arabic passages without re-OCRing readable body text.

Poppler supplies image geometry in a disposable directory. Tesseract reads only
uncovered image crops. Insertions require unique preceding/following digital
text anchors in the original extraction, so uncertain placement is not guessed.
"""
import os
import re
import subprocess
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET
import unicodedata as ud
from PIL import ImageOps
import reserve_policy
import arabic_quality

AR = re.compile(r"[\u0621-\u064a\u0750-\u077f\u08a0-\u08ff]")


def layout(path, page):
    with tempfile.TemporaryDirectory(prefix="pdfscan-regions-") as tmp:
        alias = Path(tmp) / "input.pdf"
        alias.symlink_to(Path(path).resolve())
        return subprocess.run(
            ["pdftohtml", "-q", "-xml", "-stdout", "-zoom", "1",
             "-f", str(page), "-l", str(page), str(alias)],
            cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=30, check=True, env=dict(os.environ, LC_ALL="C")
        ).stdout


def rect(node):
    x, y = float(node.attrib["left"]), float(node.attrib["top"])
    return x, y, x+float(node.attrib["width"]), y+float(node.attrib["height"])


def overlap(a, b):
    return max(0, min(a[2],b[2])-max(a[0],b[0])) * max(0, min(a[3],b[3])-max(a[1],b[1]))


def normalized(text):
    return re.sub(r"\s+", " ", reserve_policy.normalize(text)).strip()


def acceptable(text, score):
    value = normalized(text)
    letters = [c for c in value if c.isalpha()]
    ar = len(AR.findall(value))
    if (score < 55 or ar < 8 or len(value.split()) < 2 or not letters
            or ar / len(letters) < .92 or re.search(r"[�\ue000-\uf8ff]", value)):
        return False
    # Numbers and Quran symbols are not silently discarded; obvious digit
    # corruption is rejected. Genuine numbered verses need later verification.
    return not re.search(r"[0-9]{3,}|[A-Za-zА-Яа-я]", value)


def recover(raw, image, xml, recognize):
    root = ET.fromstring(xml)
    page = root.find(".//page")
    if page is None:
        return raw, 0, 0
    w, h = float(page.attrib["width"]), float(page.attrib["height"])
    if w <= 0 or h <= 0 or abs((image.width/image.height)/(w/h)-1) > .04:
        return raw, 0, 0
    lines = raw.splitlines()
    values = [normalized(x) for x in lines]
    text_boxes = []
    anchors = []
    for node in page.findall("text"):
        box = rect(node)
        text = normalized("".join(node.itertext()))
        if not text:
            continue
        text_boxes.append(box)
        if len(text) >= 12 and not AR.search(text) and values.count(text) == 1:
            anchors.append((box, values.index(text)))
    inserts = []
    attempted = 0
    seen = []
    for node in sorted(page.findall("image"), key=lambda x: rect(x)[1]):
        box = rect(node)
        x0,y0,x1,y1 = box
        bw,bh = x1-x0,y1-y0
        if not (.15*w <= bw <= .97*w and .012*h <= bh <= .28*h
                and bw >= 1.15*bh and y0 >= .07*h and y1 <= .94*h):
            continue
        area = bw*bh
        # Reject decorative backgrounds/overlaid vector text and duplicates.
        if any(overlap(box,b) > .18*min(area,max(1,(b[2]-b[0])*(b[3]-b[1])))
               for b in text_boxes):
            continue
        if any(overlap(box,b) > .70*area for b in seen):
            continue
        seen.append(box)
        before = [(b,i) for b,i in anchors if b[3] <= y0+1]
        after = [(b,i) for b,i in anchors if b[1] >= y1-1]
        if not before or not after:
            continue
        a = max(before,key=lambda z:z[0][3])
        b = min(after,key=lambda z:z[0][1])
        if not (a[1] < b[1] and y0-a[0][3] < .16*h and b[0][1]-y1 < .16*h):
            continue
        # If other extracted text lies between anchors, placement is ambiguous.
        if any(values[i] for i in range(a[1]+1,b[1])):
            continue
        crop = image.crop((max(0,int(x0*image.width/w)-4),
                           max(0,int(y0*image.height/h)-4),
                           min(image.width,int(x1*image.width/w)+4),
                           min(image.height,int(y1*image.height/h)+4)))
        if crop.width < 40 or crop.height < 12:
            continue
        # Scale smaller snippets, but retain diacritics (no hard thresholding).
        factor = min(3.0, max(1.0, 150.0/crop.height), 2400.0/crop.width)
        if factor > 1:
            crop = crop.resize((round(crop.width*factor),round(crop.height*factor)))
        crop = ImageOps.autocontrast(crop.convert("L"), cutoff=.1)
        if crop.getextrema()[0] > 230:
            continue
        if attempted >= 8:
            break
        attempted += 1
        text, score = recognize(crop, "ara", 7 if crop.height < crop.width*.16 else 6)
        if not acceptable(text, score):
            continue
        value = normalized(text)
        if value in normalized(raw) or any(value == t for _,t in inserts):
            continue
        inserts.append((b[1], value))
    for index,value in sorted(inserts,key=lambda x:x[0],reverse=True):
        lines[index:index] = ["",value,""]
    return "\n".join(lines), len(inserts), attempted


def recover_corrupt(raw, image, xml, recognize):
    """Retry damaged digital Arabic using the coordinates of that text line.

    Do not substitute text if geometry is ambiguous or if OCR loses a number.
    No whole-page reconstruction is performed here.
    """
    root = ET.fromstring(xml)
    page = root.find(".//page")
    if page is None:
        return raw, 0, 0
    w, h = float(page.attrib["width"]), float(page.attrib["height"])
    if w <= 0 or h <= 0 or abs((image.width/image.height)/(w/h)-1) > .04:
        return raw, 0, 0
    lines = raw.splitlines()
    keys = [normalized(x) for x in lines]
    nodes = [(rect(n), normalized("".join(n.itertext()))) for n in page.findall("text")]
    repaired = attempted = 0
    for box, source in nodes:
        if not arabic_quality.dominant(source) or not arabic_quality.corrupt(source):
            continue
        if keys.count(source) != 1:
            continue
        x0,y0,x1,y1 = box
        if x1 <= x0 or y1 <= y0:
            continue
        area = (x1-x0)*(y1-y0)
        if any(other != box and overlap(box, other) > .15*area for other,_ in nodes):
            continue
        if attempted >= 12:
            break
        crop = image.crop((max(0,int(x0*image.width/w)-6),
                           max(0,int(y0*image.height/h)-8),
                           min(image.width,int(x1*image.width/w)+6),
                           min(image.height,int(y1*image.height/h)+8)))
        if crop.width < 40 or crop.height < 12:
            continue
        factor = min(3.0, max(1.0, 150.0/crop.height), 2800.0/crop.width)
        if factor > 1:
            crop = crop.resize((round(crop.width*factor),round(crop.height*factor)))
        crop = ImageOps.autocontrast(crop.convert("L"),cutoff=.1)
        attempted += 1
        candidate, score = recognize(crop,"ara",7 if crop.height < crop.width*.16 else 6)
        if score >= 65 and arabic_quality.suitable(source,candidate):
            lines[keys.index(source)] = arabic_quality.pack_candidate(lines[keys.index(source)],normalized(candidate))
            repaired += 1
    return "\n".join(lines), repaired, attempted
