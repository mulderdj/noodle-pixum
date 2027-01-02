FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends libcairo2 libpangocairo-1.0-0 fontconfig && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./
COPY static static
# For texts in drawings (svg.py); the image has no other fonts.
RUN ln -s /app/static/fonts/print /usr/local/share/fonts/album-maker && fc-cache -f
RUN useradd -u 1000 app && mkdir /data && chown app /data
USER app
ENV DATA_DIR=/data
EXPOSE 8095
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8095"]
