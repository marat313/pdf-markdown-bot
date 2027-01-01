"""Public data only. No documents, tokens or queries leave the bot for matching."""

from pathlib import Path
import hashlib, time, requests


def download(url, target, digest):
    for delay in (0, 2, 5):
        time.sleep(delay)
        try:
            r = requests.get(url, timeout=40)
            r.raise_for_status()
            if hashlib.sha256(r.content).hexdigest() != digest:
                raise ValueError("Check upstream version before updating digest")
            Path(target).write_bytes(r.content)
            return
        except (requests.RequestException, ValueError) as exc:
            print(target, type(exc).__name__)
    raise RuntimeError(f"Cannot verify {target}")


MODELS = ("uzb", "uzb_cyrl", "tur", "kaz", "kir", "fas")

if __name__ == "__main__":
    folder = Path("/usr/share/tesseract-ocr/5/tessdata")
    # OCR models are installed by APT from signed Debian package metadata.
    for lang in MODELS:
        model = folder / (lang + ".traineddata")
        if not model.is_file() or model.stat().st_size == 0:
            raise RuntimeError(f"Missing packaged OCR model: {lang}")
    try:
        download(
            "https://tanzil.net/pub/download/index.php?quranType=uthmani&outType=txt-2&agree=true",
            "q.txt",
            "bf4f57b968d03f4131c070b1e285da9be0e0a108a21c910e872801ca273312c8",
        )
        download(
            "https://tanzil.net/res/text/metadata/quran-data.xml",
            "meta.xml",
            "8867c1d88191472adec9db694b3cd9f135b1a2ef580574d32cf888dcb22c5c7a",
        )
    except RuntimeError:
        print("Reference comparison unavailable. OCR remains enabled.")
