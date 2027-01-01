# Third-party components and licensing

PdfScan depends on third-party software and reference data. Their original licenses and notices remain applicable.

- [PyMuPDF](https://github.com/pymupdf/PyMuPDF) and [PyMuPDF4LLM](https://github.com/pymupdf/pymupdf4llm): AGPL-3.0 or commercial licensing from Artifex. Review the applicable license for the pinned versions before distribution or network deployment.
- [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) and [tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast): see upstream licenses and notices.
- [Poppler](https://poppler.freedesktop.org/), [OpenCV](https://opencv.org/), [Python](https://www.python.org/), and Python dependencies: see their upstream licenses and installed distribution metadata.
- [Telegram Bot API server](https://github.com/tdlib/telegram-bot-api): see its upstream license.
- Quran text and metadata: [Tanzil Project](https://tanzil.net/). Respect the [Tanzil text license](https://tanzil.net/docs/Text_License), including attribution, verbatim reproduction and preservation of copyright notices. Reference data are downloaded at image build time rather than bundled in the source repository.

The repository's own source license is pending maintainer confirmation. AGPL-3.0 is a candidate given the document engine's licensing. This notice is not a comprehensive dependency audit and does not grant rights to third-party material.
