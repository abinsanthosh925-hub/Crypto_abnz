FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    FRONTEND_FILE="/app/frontend/CryptoMind AI.html" \
    SNAPSHOT_DIR=/data/snapshots

COPY . /src

RUN mkdir -p /app/backend/app/connectors /app/frontend /data/snapshots \
 && cd /src \
 && mv main.py service.py config.py cache.py http.py models.py providers.py storage.py logging_setup.py /app/backend/app/ \
 && mv base.py binance.py bybit.py okx.py /app/backend/app/connectors/ \
 && mv "CryptoMind AI.html" /app/frontend/ \
 && cp requirements.txt /app/backend/ \
 && touch /app/backend/app/__init__.py /app/backend/app/connectors/__init__.py

WORKDIR /app/backend
RUN pip install --no-cache-dir -r requirements.txt

RUN useradd -m -u 10001 app && chown -R app /data /app
USER app
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
