# backend: FastAPI + asyncpg. Один образ для API, миграций и воркеров.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Отдельный непривилегированный пользователь.
RUN addgroup --system cluster && adduser --system --ingroup cluster cluster

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY migrations ./migrations

# Каталог для файловых логов с ротацией (RotatingFileHandler).
RUN mkdir -p /var/log/cluster && chown -R cluster:cluster /var/log/cluster /app
USER cluster

EXPOSE 8000

# По умолчанию — API; воркер и миграции переопределяют command в Compose.
CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
