# PdfScan 4.0

A self-hosted Telegram assistant for converting documents into searchable, structured text for reading and AI workflows, with multilingual OCR and optional Quran reference comparison.

[Русская документация](README.ru.md) · [Local Bot API deployment (Russian)](ORACLE.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## Features

- Convert PDF to Markdown, plain text, HTML, DOCX, EPUB or PDF; import supported text/document formats.
- Extract digital text and use Tesseract OCR for scanned pages, including mixed Arabic and Cyrillic content.
- OCR languages include English, Russian, Arabic, Uzbek (Latin and Cyrillic), Kyrgyz, Kazakh, Turkish and Persian.
- Compare recognized Quran references against a locally downloaded, checksum-verified Tanzil text. Source quotations are retained; this does not authenticate hadith or translations.
- Extract pages, split, merge, recompress PDFs, create searchable PDFs and extract images or tables.
- Process selected pages, preview a document, monitor progress, cancel work and retry marked pages.
- Browser-based uploads up to 100 MiB on the configured hosted service, with resumable chunks and encrypted checkpoint support; local Telegram Bot API deployment also supports direct large-file uploads.

## Quick start (self-hosted, single owner)

Install Docker, create your own bot through Telegram's [BotFather](https://t.me/BotFather), and obtain your numeric Telegram user ID. Clone this repository and build the image:

```sh
git clone https://github.com/marat313/pdf-markdown-bot.git
cd pdf-markdown-bot
docker build -t pdfscan .
```

Create a local `.env` file with permissions restricted to your account, containing your own `BOT_TOKEN` and `OWNER_ID`. Never commit or share this file. Then start a single instance in long-polling mode (ensure your bot has no active webhook):

```sh
docker run --rm --env-file .env pdfscan
```

For hosting with HTTPS and large browser uploads, configure `RENDER_EXTERNAL_URL` and `PORT` in the deployment environment. Set both secrets through the hosting provider, not in source files. Keep only one active bot instance. For local Telegram Bot API with persistent volumes, see [ORACLE.md](ORACLE.md).

## Usage

Send /start for the menu. Attach a PDF with the caption `/ai /lang uzb 1,13,50` to preview three pages of an Uzbek Latin-script document; use `uzb_cyrl` for Cyrillic. Send `/ai /lang uzb` with the full file to convert it. Markdown is the default output.

| Command | Purpose |
| --- | --- |
| /preview | Sample beginning, middle and end |
| /original | Text without the AI-oriented appendix |
| /fast or /max | Faster or more thorough OCR |
| /ocr /lang ara | Force Arabic OCR |
| /islam | Reference comparison |
| /large | Large PDF browser upload when configured |
| /status or /cancel | Monitor or cancel |
| /report | Request a separate report |

## Tests

```sh
docker build -t pdfscan .
docker run --rm -e BOT_TOKEN=test -e OWNER_ID=42 -e PDFSCAN_LOCAL=0 -e PDFSCAN_WORKERS=1 pdfscan python -m unittest -v
```

Tests use simulated Telegram interactions and synthetic documents. Image builds install version-pinned OCR language packages from signed Debian repositories; Quran reference checks may be skipped if the checksum-verified reference data are unavailable.

## Limitations and privacy

This is a self-hosted project intended for a single authorized owner. OCR, document layout reconstruction and reference matching are heuristic; verify critical quotations and original pages. The project is not a religious authority. Documents travel through Telegram and the chosen hosting provider; local processing does not imply end-to-end privacy. The application does not require paid AI APIs. Direct cloud Bot API uploads are limited by the application to 20 MB; larger PDF handling depends on deployment mode. Do not upload sensitive documents to an untrusted instance.

## Licensing and attribution

See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). The repository's own source license is pending maintainer confirmation. Public visibility alone is not permission to redistribute or modify the code.

Quran reference text: [Tanzil Project](https://tanzil.net/), subject to its [text license](https://tanzil.net/docs/Text_License). OCR data: [Tesseract tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast).

## Project status

PdfScan 4.0 is under active development. Independent adoption and production reliability have not yet been established. Reproducible bug reports using synthetic or openly licensed sample documents are welcome.
