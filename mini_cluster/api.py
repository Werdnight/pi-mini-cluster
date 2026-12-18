import json
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from mini_cluster.db import QUERIES, DbConnection, connect, migrate, sql
from mini_cluster.endpoints import Endpoints
from mini_cluster.scheduler import cancel, submit

JOB_ID: re.Pattern[str] = re.compile(r'[0-9]{1,18}')


def reply(status: int, data: object) -> Response:
    return Response(json.dumps(data, default=str), status_code=status, media_type='application/json')


def error(status: int, message: str) -> Response:
    return reply(status, {'error': message})


def fetch_job(db: DbConnection, job: int) -> dict[str, Any] | None:
    return db.execute('SELECT *,4.0*hits/points AS pi FROM jobs WHERE id=%s', (job,)).fetchone()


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
    try:
        size = int(request.headers.get('content-length', '0'))
        if not 0 < size <= 8192:
            raise ValueError('Expected JSON body of 1..8192 bytes')
        job = await run_in_threadpool(submit, json.loads(await request.body()))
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
        return reply(200, db.execute(sql((QUERIES / 'metrics.sql').read_text(encoding='utf-8'))).fetchone())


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
def job_attempts(job: str) -> Response:
    if not JOB_ID.fullmatch(job):
        return error(404, 'unknown endpoint or job')
    with connect() as db:
        if fetch_job(db, int(job)) is None:
            return error(404, 'unknown endpoint or job')
        rows = db.execute(
            'SELECT a.* FROM attempts a JOIN parts p ON p.id=a.part WHERE p.job=%s ORDER BY a.id', (int(job),)
        ).fetchall()
    return reply(200, rows)


@app.get(Endpoints.JOB_PARTS)
def job_parts(job: str) -> Response:
    if not JOB_ID.fullmatch(job):
        return error(404, 'unknown endpoint or job')
    with connect() as db:
        if fetch_job(db, int(job)) is None:
            return error(404, 'unknown endpoint or job')
        rows = db.execute('SELECT * FROM parts WHERE job=%s ORDER BY ordinal', (int(job),)).fetchall()
    return reply(200, rows)


if __name__ == '__main__':
    uvicorn.run(app, host='0.0.0.0', port=8000)
