FROM python:3.12-slim-trixie
RUN apt-get update && apt-get install -y --no-install-recommends poppler-utils tesseract-ocr tesseract-ocr-rus tesseract-ocr-eng tesseract-ocr-ara tesseract-ocr-osd tesseract-ocr-uzb=1:4.1.0-2 tesseract-ocr-uzb-cyrl=1:4.1.0-2 tesseract-ocr-tur=1:4.1.0-2 tesseract-ocr-kaz=1:4.1.0-2 tesseract-ocr-kir=1:4.1.0-2 tesseract-ocr-fas=1:4.1.0-2 fonts-dejavu-core libglib2.0-0t64 libgomp1 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
RUN pip install --no-cache-dir 'cryptography>=46,<51' pymupdf4llm==0.0.27 pymupdf==1.26.6 'requests>=2.32.4,<3' 'Pillow>=11,<14' python-docx==1.2.0 'markdown-it-py>=4.0.0,<5' 'beautifulsoup4>=4.13.0,<5' opencv-python-headless==4.12.0.88
COPY resources.py .
RUN python resources.py
COPY *.py upload.js ./
ENV OMP_THREAD_LIMIT=1 OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
RUN install -d -m 700 -o 10001 -g 10001 /state
USER 10001:10001
CMD ["python","-u","bot.py"]
