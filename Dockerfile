FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    APP_ENV=production EMBED_BACKEND=onnx FASTEMBED_CACHE_PATH=/app/.models WEB_CONCURRENCY=2

WORKDIR /app
COPY requirements-deploy.txt .
RUN pip install -r requirements-deploy.txt

# Bake the embedding model into the image so containers start without a download.
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('sentence-transformers/all-MiniLM-L6-v2')"

COPY . .

# Render passes service env vars as build args. Locally: --build-arg PDF_URL=...
ARG PDF_URL=""
RUN PDF_URL="$PDF_URL" python -m scripts.fetch_and_ingest

RUN useradd --create-home --uid 10001 app && mkdir -p instance && chown -R app:app /app
USER app
ENV HF_HUB_OFFLINE=1

EXPOSE 8000
# gthread workers handle long-lived SSE streams. Worker count comes from WEB_CONCURRENCY.
CMD ["sh", "-c", "exec gunicorn wsgi:app --bind 0.0.0.0:${PORT:-8000} --worker-class gthread --threads 8 --timeout 120 --access-logfile -"]
