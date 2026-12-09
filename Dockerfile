FROM python:3.12-bookworm AS base
WORKDIR /app
COPY .wheels/ /wheels/
RUN pip install --no-cache-dir --find-links=/wheels 'psycopg[binary]==3.2.3'
COPY *.py ./
COPY sql sql
ENV PYTHONUNBUFFERED=1
USER nobody
FROM base AS api
CMD ["python","api.py"]
FROM base AS worker
CMD ["python","worker.py"]
