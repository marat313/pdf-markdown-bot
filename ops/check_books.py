"""Private regression test. Run with local PDFs, no file uploads or book text output."""
import hashlib
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bot
import isolated

expected = {
    "5ba977900e25523d4ab35a62f39030c721cfb276eacfeefbc1835f75c7f597cb":
        "9a19bfa5924a97457d84d482d3cd79c82aea11c6825590ec6a5b53d2c6e01841",
    "ffd9907d73a1cba7dc1418aadbda80868fb5f1a3c0319aa78ee7833866434a12":
        "c33af399e2fd3e0f66812972e21c99733d58c24010a433963b1606b5f1ea5a6c",
}
if __name__ == "__main__":
    os.environ["PDFSCAN_WORKERS"] = "4"
    for filename in sys.argv[1:]:
        data = Path(filename).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest not in expected:
            sys.exit("Unknown input")
        started = time.monotonic()
        pages = isolated.convert(None, data, bot.DEFAULT.copy(), lambda *_:None, lambda:None, print)[0]
        if hashlib.sha256(str(pages).encode()).hexdigest() != expected.pop(digest):
            sys.exit("Review changed page text or OCR environment")
        print(len(pages), "pages verified in", round(time.monotonic()-started, 2))
    if expected:
        sys.exit("Missing input")
