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
FROM base AS worker
CMD ["python","worker.py"]
