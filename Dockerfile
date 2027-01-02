FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends libcairo2 libpangocairo-1.0-0 fontconfig && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./
COPY static static
COPY claude claude
# For texts in drawings (svg.py); the image has no other fonts.
RUN ln -s /app/static/fonts/print /usr/local/share/fonts/album-maker && fc-cache -f
RUN useradd -m -u 1000 app && mkdir /data && chown app /data
USER app
ENV DATA_DIR=/data
EXPOSE 8095
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8095/healthz')"]
# One process only: exports, locks and caches live in its memory.
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8095", "--workers", "1"]
