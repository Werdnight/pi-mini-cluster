FROM python:3.12-bookworm AS base
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /uvx /bin/
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-cache --no-install-project
COPY mini_cluster ./mini_cluster
ENV PATH="/app/.venv/bin:$PATH"
USER nobody
FROM base AS api
CMD ["python","-m","mini_cluster.api"]
FROM python:3.12-slim AS worker
WORKDIR /app
ENV PYTHONUNBUFFERED=1
# В образе воркера нет ни драйвера БД, ни HTTP-фреймворка: только расчёт и
# разговор с API по HTTP на стандартной библиотеке. Копируются лишь файлы,
# которые нужны воркеру: ни базы, ни планировщика, ни драйвера.
COPY mini_cluster/__init__.py mini_cluster/endpoints.py mini_cluster/model.py mini_cluster/types.py mini_cluster/worker.py ./mini_cluster/
USER nobody
CMD ["python","-m","mini_cluster.worker"]
