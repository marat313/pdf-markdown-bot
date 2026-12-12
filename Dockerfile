FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-rus tesseract-ocr-eng tesseract-ocr-ara && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir pymupdf4llm==0.0.27 pymupdf==1.26.6 'requests>=2.32.4,<3'
WORKDIR /app
COPY bot.py .
ENV OMP_THREAD_LIMIT=1
USER 10001
CMD ["python","-u","bot.py"]
