# backend: FastAPI + asyncpg. Один образ для API, миграций и воркеров.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /uvx /bin/

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# Отдельный непривилегированный пользователь.
RUN addgroup --system cluster && adduser --system --ingroup cluster cluster

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-cache --no-install-project

COPY app ./app
COPY migrations ./migrations

ENV PATH="/app/.venv/bin:$PATH"

# Каталог для файловых логов с ротацией (RotatingFileHandler).
RUN mkdir -p /var/log/cluster && chown -R cluster:cluster /var/log/cluster /app
USER cluster

EXPOSE 8000

# По умолчанию — API; воркер и миграции переопределяют command в Compose.
CMD ["uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
