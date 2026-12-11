FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    FRONTEND_FILE="/app/frontend/CryptoMind AI.html" \
    SNAPSHOT_DIR=/data/snapshots

COPY . /src

RUN set -e; \
 mkdir -p /app/backend/app/connectors /app/frontend /data/snapshots; \
 miss=""; \
 for f in main.py service.py config.py cache.py http.py models.py providers.py storage.py logging_setup.py; do \
   p=$(find /src -type f -name "$f" ! -path "*/tests/*" | head -n1); \
   if [ -n "$p" ]; then cp "$p" /app/backend/app/; else miss="$miss $f"; fi; \
 done; \
 for f in base.py binance.py bybit.py okx.py; do \
   p=$(find /src -type f -name "$f" ! -path "*/tests/*" | head -n1); \
   if [ -n "$p" ]; then cp "$p" /app/backend/app/connectors/; else miss="$miss $f"; fi; \
 done; \
 p=$(find /src -type f -name "CryptoMind AI.html" | head -n1); \
 if [ -n "$p" ]; then cp "$p" "/app/frontend/CryptoMind AI.html"; else miss="$miss CryptoMind-AI.html"; fi; \
 p=$(find /src -type f -name "requirements.txt" | head -n1); \
 if [ -n "$p" ]; then cp "$p" /app/backend/requirements.txt; else miss="$miss requirements.txt"; fi; \
 touch /app/backend/app/__init__.py; cp /src/__init__.py /app/backend/app/connectors/__init__.py; \
 if [ -n "$miss" ]; then echo "MISSING FILES:$miss"; exit 1; fi

WORKDIR /app/backend
RUN pip install --no-cache-dir -r requirements.txt

RUN useradd -m -u 10001 app && chown -R app /data /app
USER app
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
