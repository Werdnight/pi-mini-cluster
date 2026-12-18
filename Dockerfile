FROM python:3.12-bookworm AS base
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /uvx /bin/
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-cache --no-install-project
COPY *.py ./
COPY sql sql
ENV PATH="/app/.venv/bin:$PATH"
USER nobody
FROM base AS api
CMD ["python","api.py"]
FROM python:3.12-slim AS worker
WORKDIR /app
ENV PYTHONUNBUFFERED=1
# В образе воркера нет ни драйвера БД, ни HTTP-фреймворка: только расчёт и
# разговор с API по HTTP на стандартной библиотеке.
COPY model.py worker.py ./
USER nobody
CMD ["python","worker.py"]
