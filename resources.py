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


MODELS = {
    "uzb": "0e39021eefe692906b50d9bd22e580fa57fe43fa35db6846ad8b6369ddc21ea8",
    "uzb_cyrl": "a2fe0b3f0eb4a5e46252470160ad51cc5f3c4c0f390ba67d1911beb0dbe80cc8",
    "tur": "7393381111e1152420fc4092cb44eef4237580d21b92bf30d7d221aad192c6b7",
    "kaz": "fcc01eed3815a42b9c6321c4c9d3606f39b166cbf95ade98b7d8d12063eae53d",
    "kir": "9777956300900b528d26932cf80693f95e75143433fb851d567194bcc38a31ae",
    "fas": "db1c0a91208aff00d3cf1ed2c1d23f76419afd5f024688b4f71adc3f2ce4a505",
}
if __name__ == "__main__":
    folder = Path("/usr/share/tesseract-ocr/5/tessdata")
    for lang, sha in MODELS.items():
        name = lang + ".traineddata"
        download(
            "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/"
            + name,
            folder / name,
            sha,
        )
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
