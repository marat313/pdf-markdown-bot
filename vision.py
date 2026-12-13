"""One bounded raster at a time. Never apply thresholding to the PDF itself."""

import re, subprocess, statistics, hashlib
from collections import defaultdict
from PIL import Image, ImageOps
import pymupdf as pdf

LANGS = "rus eng ara uzb uzb_cyrl kir kaz tur fas".split()


def language(raw):
    # Determine the dominant script, not the first Arabic quotation on a page.
    ar = len(re.findall(r"[ء-ي]", raw))
    cy = len(re.findall(r"[А-Яа-яЁёЎўҚқҒғҲҳ]", raw))
    la = len(re.findall(r"[A-Za-z]", raw))
    if ar > max(cy, la) * 1.5 and ar >= 3:
        return "fas" if re.search(r"[پچگژ]", raw) else "ara"
    if la >= cy and la >= ar and la >= 3:
        if re.search(r"[og][ʻ’‘ʼ']", raw, re.I):
            return "uzb"
        if re.search(r"[ıİğş]", raw):
            return "tur"
        return "eng"
    for pattern, lang in [
        ("ў|ҳ", "uzb_cyrl"),
        ("ә|і|ұ", "kaz"),
        ("ң|ө|ү", "kir"),
        ("[پچگژ]", "fas"),
        ("қ|ғ", "uzb_cyrl"),
        ("[а-яё]", "rus"),
        ("[og][ʻ’‘ʼ']", "uzb"),
        ("[ıİğş]", "tur"),
    ]:
        if re.search(pattern, raw, re.I):
            return lang
    return "eng"


def run(image, args, timeout=70):
    import io

    buf = io.BytesIO()
    image.save(buf, format="PNG", dpi=(300, 300), compress_level=1)
    return subprocess.run(
        ["tesseract", "stdin", "stdout", *args],
        input=buf.getvalue(),
        capture_output=True,
        check=True,
        timeout=timeout,
    ).stdout


def prep(im, arabic=False):
    import numpy as np, cv2

    cv2.setNumThreads(1)
    im = ImageOps.autocontrast(im, cutoff=0.1)
    small = im.copy()
    small.thumbnail((1000, 1000))
    arr = np.array(small)
    edges = cv2.Canny(arr, 60, 160)
    # Rectify strong, isolated four-sided page outlines on photographs.
    contours, _ = cv2.findContours(
        cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8)),
        cv2.RETR_EXTERNAL,
        cv2.CHAIN_APPROX_SIMPLE,
    )
    if contours:
        c = max(contours, key=cv2.contourArea)
        poly = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)
        if (
            len(poly) == 4
            and cv2.isContourConvex(poly)
            and 0.65 * arr.size < cv2.contourArea(poly) < 0.98 * arr.size
        ):
            pts = poly.reshape(4, 2).astype("float32")
            total = pts.sum(axis=1)
            diff = pts[:, 0] - pts[:, 1]
            order = [total.argmin(), diff.argmax(), total.argmax(), diff.argmin()]
            if len(set(order)) == 4:
                w, h = im.size
                src = (pts[order] * [w / small.width, h / small.height]).astype(
                    "float32"
                )
                dest = np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
                im = Image.fromarray(
                    cv2.warpPerspective(
                        np.asarray(im),
                        cv2.getPerspectiveTransform(src, dest),
                        (w, h),
                        borderValue=255,
                    )
                )
                edges[:] = 0
    lines = cv2.HoughLinesP(
        edges,
        1,
        np.pi / 360,
        35,
        minLineLength=max(45, arr.shape[1] // 10),
        maxLineGap=14,
    )
    if lines is not None:
        angles = [
            np.degrees(np.arctan2(y2 - y, x2 - x))
            for x, y, x2, y2 in lines[:, 0]
            if x2 > x
        ]
        angles = [a for a in angles if abs(a) < 7]
        if len(angles) >= 4 and abs(np.median(angles)) > 0.3:
            im = im.rotate(
                float(np.median(angles)),
                resample=Image.Resampling.BICUBIC,
                expand=True,
                fillcolor=255,
            )
    a = np.array(im)
    # Whiten narrow, nearly black scanner borders, never crop text.
    for side in (a, a[::-1], a.T, a.T[::-1]):
        for row in side[: len(side) // 40]:
            if np.mean(row) > 50:
                break
            row[:] = 255
    if not arabic:
        a = cv2.medianBlur(a, 3)
        a = cv2.adaptiveThreshold(
            a, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 41, 14
        )
    return Image.fromarray(a)


def level_lines(im):
    # Estimate book curvature from several independent long text baselines.
    # Work in narrow strips so a large scan never needs full-size float maps.
    import numpy as np, cv2

    w, h = im.size
    thumb = im.resize((700, max(100, int(700 * h / w)))) if 0.55 < w / h < 1.6 else None
    if thumb is None:
        return im
    ink = (np.array(thumb) < 138).astype(np.uint8)
    spans = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, np.ones((2, 18), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(spans)
    shapes = []
    for x, y, width, height, _ in stats[1:]:
        if width < 420 or height > 50 or height < 6:
            continue
        xx = []
        yy = []
        for start in range(x, x + width - 24, 24):
            row = np.where(ink[y : y + height, start : start + 24])[0]
            if len(row) > 12:
                xx.append(start + 12)
                yy.append(np.percentile(row, 85))
        if len(xx) < 14:
            continue
        coeff = np.polyfit(xx, yy, 2)
        if np.median(np.abs(np.polyval(coeff, xx) - yy)) < 2:
            shapes.append(coeff[0])
    if len(shapes) < 5:
        return im
    a = float(np.median(shapes))
    if (
        not 3 < abs(a) * 350**2 < 20
        or np.median(np.abs(np.array(shapes) - a)) > abs(a) * 0.5
    ):
        return im
    dx = np.arange(w, dtype=np.float32)
    offset = a * ((dx * 700 / w - 350) ** 2 - 350**2 / 2) * w / 700
    original = np.asarray(im)
    out = np.empty_like(original)
    for start in range(0, h, 128):
        ys = np.arange(start, min(start + 128, h), dtype=np.float32)[:, None] + offset
        out[start : start + 128] = cv2.remap(
            original,
            np.broadcast_to(dx, ys.shape),
            ys,
            cv2.INTER_LINEAR,
            borderValue=255,
        )
    return Image.fromarray(out)


def read(im, lang, psm):
    rows = run(im, ["-l", lang, "--psm", str(psm), "tsv"]).decode().splitlines()
    blocks = defaultdict(lambda: defaultdict(list))
    scores = []
    for row in rows:
        t = row.split("\t", 11)
        if len(t) == 12 and t[0] == "5" and t[11].strip():
            blocks[t[2], t[3]][t[4]].append(t[11].strip())
            scores.append(float(t[10]))
    return "\n\n".join(
        "\n".join(" ".join(line) for line in block.values())
        for block in blocks.values()
    ), round(statistics.mean(scores)) if scores else 0


def raster(page, scale):
    s = min(scale, 3500 / max(page.rect.width, page.rect.height, 1))
    pix = page.get_pixmap(matrix=pdf.Matrix(s, s), colorspace=pdf.csGRAY)
    return Image.frombytes("L", (pix.width, pix.height), pix.samples)


def ocr(page, lang="auto", deep=False, search=False, cache=None):
    im = raster(page, 4.17 if deep else 3)
    if not search and im.getextrema() == (255, 255):
        return "", 0
    if cache is None or search:
        return read_page(im, lang, deep, search)
    digest = hashlib.sha256()
    for y in range(0, im.height, 128):
        digest.update(im.crop((0, y, im.width, min(im.height, y + 128))).tobytes())
    key = (im.size, lang, deep, digest.digest())
    if key in cache.results:
        cache.hits += 1
        return cache.results[key]
    result = read_page(im, lang, deep, search)
    if result[0] and len(result[0]) < 12000:
        if len(cache.results) >= 512:
            cache.results.pop(next(iter(cache.results)))
        cache.results[key] = result
    return result


def read_page(im, lang, deep, search):
    if deep or search:
        try:
            osd = run(im, ["-l", "osd", "--psm", "0"], 15).decode()
            angle = int(re.search(r"Rotate: (\d+)", osd)[1])
            confidence = float(re.search(r"Orientation confidence: ([\d.]+)", osd)[1])
            if angle and confidence >= 4:
                im = im.rotate(-angle, expand=True)
        except (subprocess.SubprocessError, TypeError, ValueError):
            pass
    model = lang if lang != "auto" else "rus+eng+ara"
    if search:
        return run(im, ["-l", model, "--dpi", "300", "pdf"])
    text, score = read(im, model, 3)
    if deep or score < 68:
        guess = language(text)
        second = (
            model
            if lang != "auto"
            else {
                "rus": "rus+uzb_cyrl+kir",
                "eng": "eng+uzb+tur",
                "ara": "ara+fas",
            }.get(guess, guess)
        )
        if lang == "auto" and re.search(r"[ء-ي]", text) and "ara" not in second and "fas" not in second:
            second += "+ara"
        try:
            prepared = prep(im, "ara" in second or "fas" in second)
            if deep:
                prepared = level_lines(prepared)
            alt, conf = read(prepared, second, 6)
            # Do not replace an Arabic-containing reading with an alternative
            # that has lost all Arabic; confidence alone cannot detect that loss.
            lost_arabic = len(re.findall(r"[ء-ي]", text)) >= 5 and not re.search(r"[ء-ي]", alt)
            if alt and not lost_arabic and len(alt) >= 0.65 * len(text) and (conf > score or not text):
                text, score = alt, conf
        except (subprocess.SubprocessError, ValueError):
            pass
    return text, score
