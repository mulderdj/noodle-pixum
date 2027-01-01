FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY mcfx_writer.py exporter.py server.py ./
COPY static static
RUN useradd -u 1000 app && mkdir /data && chown app /data
USER app
ENV DATA_DIR=/data
EXPOSE 8095
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8095"]
