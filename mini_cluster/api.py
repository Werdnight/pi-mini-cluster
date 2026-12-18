import json
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from mini_cluster import config
from mini_cluster.db import QUERIES, DbConnection, connect, migrate, sql
from mini_cluster.endpoints import Endpoints
from mini_cluster.scheduler import cancel, submit
from mini_cluster.validation import parse_request_json

JOB_ID: re.Pattern[str] = re.compile(r'[0-9]{1,18}')


def reply(status: int, data: object) -> Response:
    return Response(
        json.dumps(data, default=str, ensure_ascii=False),
        status_code=status,
        media_type='application/json; charset=utf-8',
    )


def error(status: int, message: str) -> Response:
    return reply(status, {'error': message})


def fetch_job(db: DbConnection, job: int) -> dict[str, Any] | None:
    return db.execute('SELECT * FROM jobs WHERE id=%s', (job,)).fetchone()


def _int_query(value: str | None, name: str, low: int, high: int | None = None) -> int | None:
    if value is None:
        return None
    if not value.strip():
        raise ValueError(f'{name}: expected integer')
    try:
        number = int(value)
    except ValueError as exc:
        raise ValueError(f'{name}: expected integer') from exc
    if number < low or (high is not None and number > high):
        bounds = f'{low}..{high}' if high is not None else f'>={low}'
        raise ValueError(f'{name}: expected integer {bounds}')
    return number


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    migrate()
    yield


app = FastAPI(title='Mini cluster API', lifespan=lifespan)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException) -> Response:
    if exc.status_code == 404:
        message = 'unknown endpoint or job' if request.method == 'GET' else 'unknown endpoint'
        return error(404, message)
    return error(exc.status_code, str(exc.detail))


@app.post(Endpoints.JOBS)
async def create_job(request: Request) -> Response:
    lengths = request.headers.getlist('content-length')
    if not lengths:
        return error(411, 'Content-Length required')
    if len(set(lengths)) > 1:
        return error(400, 'Conflicting Content-Length headers')
    raw_length = lengths[0].strip()
    try:
        length = int(raw_length)
    except ValueError:
        return error(400, 'Invalid Content-Length')
    if length < 0:
        return error(400, 'Invalid Content-Length')
    if length > config.MAX_REQUEST_BYTES:
        return error(413, f'Request body exceeds {config.MAX_REQUEST_BYTES} bytes')

    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > length:
            return error(400, 'Request body exceeds Content-Length')
        body.extend(chunk)
    if len(body) != length:
        return error(400, 'Request body is shorter than Content-Length')

    try:
        payload = parse_request_json(bytes(body))
        job = await run_in_threadpool(submit, payload)
    except ValueError as exc:
        return error(400, str(exc))
    return reply(201, {'id': job})


@app.delete(Endpoints.JOB)
def delete_job(job: str) -> Response:
    if not JOB_ID.fullmatch(job):
        return error(404, 'unknown job')
    try:
        state = cancel(int(job))
    except KeyError:
        return error(404, 'unknown job')
    return reply(200, {'state': state})


@app.get(Endpoints.HEALTH)
def health() -> Response:
    with connect() as db:
        return reply(200, db.execute('SELECT true AS healthy').fetchone())


@app.get(Endpoints.METRICS)
def metrics() -> Response:
    with connect() as db:
        metrics_sql = sql((QUERIES / 'metrics.sql').read_text(encoding='utf-8'))
        return reply(200, db.execute(metrics_sql, (config.WORKER_ALIVE_SECONDS,)).fetchone())


@app.get(Endpoints.JOB)
def get_job(job: str) -> Response:
    if not JOB_ID.fullmatch(job):
        return error(404, 'unknown endpoint or job')
    with connect() as db:
        row = fetch_job(db, int(job))
    if row is None:
        return error(404, 'unknown endpoint or job')
    return reply(200, row)


@app.get(Endpoints.JOB_ATTEMPTS)
def job_attempts(job: str, request: Request) -> Response:
    if not JOB_ID.fullmatch(job):
        return error(404, 'unknown endpoint or job')
    try:
        limit = _int_query(request.query_params.get('limit'), 'limit', 1, 500) or 500
        after = _int_query(request.query_params.get('after'), 'after', 0)
    except ValueError as exc:
        return error(400, str(exc))
    with connect() as db:
        if fetch_job(db, int(job)) is None:
            return error(404, 'unknown endpoint or job')
        rows = db.execute(
            """SELECT a.*, p.kind FROM attempts a JOIN parts p ON p.id=a.part
            WHERE p.job=%s AND a.id>%s ORDER BY a.id LIMIT %s""",
            (int(job), -1 if after is None else after, limit + 1),
        ).fetchall()
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_after = rows[-1]['id'] if has_more and rows else None
    return reply(200, {'items': rows, 'next_after': next_after})


@app.get(Endpoints.JOB_PARTS)
def job_parts(job: str, request: Request) -> Response:
    if not JOB_ID.fullmatch(job):
        return error(404, 'unknown endpoint or job')
    try:
        full_raw = request.query_params.get('full')
        if full_raw is None or full_raw == '0':
            full = False
        elif full_raw == '1':
            full = True
        else:
            raise ValueError('full: expected 1')
        max_limit = 20 if full else 1000
        limit = _int_query(request.query_params.get('limit'), 'limit', 1, max_limit) or max_limit
        after = _int_query(request.query_params.get('after'), 'after', 0)
    except ValueError as exc:
        return error(400, str(exc))
    with connect() as db:
        if fetch_job(db, int(job)) is None:
            return error(404, 'unknown endpoint or job')
        rows = db.execute(
            'SELECT * FROM parts WHERE job=%s AND ordinal>%s ORDER BY ordinal LIMIT %s',
            (int(job), -1 if after is None else after, limit + 1),
        ).fetchall()
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_after = rows[-1]['ordinal'] if has_more and rows else None
    items: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        if not full:
            item.pop('payload', None)
            item.pop('result', None)
        items.append(item)
    return reply(200, {'items': items, 'next_after': next_after})


if __name__ == '__main__':
    uvicorn.run(app, host='0.0.0.0', port=8000)
