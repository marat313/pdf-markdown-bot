# Contributing to PdfScan

Open an issue describing the problem, expected behavior, deployment mode, and version. Include a minimal synthetic or openly licensed reproduction, not private documents or credentials.

For changes, fork the repository and work on a separate branch after confirming the source licensing terms. Keep changes focused. Add or update tests, and run:

```sh
docker build -t pdfscan .
docker run --rm -e BOT_TOKEN=test -e OWNER_ID=42 -e PDFSCAN_LOCAL=0 -e PDFSCAN_WORKERS=1 pdfscan python -m unittest -v
```

Describe the change, limitations, and tests in a pull request. Preserve source quotations and attribution. Do not silently replace OCR output with reference text or treat reference matching as religious authentication.
