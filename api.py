import json
import re
from contextlib import asynccontextmanager

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from auth import RoleConflict, admin_ok, issue, list_tokens, revoke, verify
from db import SQL, connect, migrate, sql
from scheduler import cancel, submit

JOB_ID = re.compile(r'[0-9]{1,18}')


def reply(status, data):
    return Response(json.dumps(data, default=str), status_code=status, media_type='application/json')


def error(status, message):
    return reply(status, {'error': message})


def require(*roles):
    """Токен из заголовка Authorization; роль проверяется по эндпоинту.

    Токена нет или он недействителен — 401: клиенту нужно выпустить новый.
    Токен настоящий, но роль не та — 403: выпускать другой не поможет.
    """

    async def dependency(request: Request):
        header = request.headers.get('authorization', '')
        if not header.startswith('Bearer '):
            raise HTTPException(401, 'требуется токен в заголовке Authorization')
        row = await run_in_threadpool(verify, header[len('Bearer ') :].strip())
        if row is None:
            raise HTTPException(401, 'токен недействителен или отозван')
        if roles and row['role'] not in roles:
            raise HTTPException(403, f'роль {row["role"]} не допущена здесь')
        return row

    return dependency


async def require_admin(request: Request):
    """Пароль администратора: он выдаёт и отзывает токены."""
    if not admin_ok(request.headers.get('x-admin-password', '')):
        raise HTTPException(401, 'неверный пароль администратора')
    return True


# Зависимости создаются один раз: так их видно и линтер, и человек.
CLIENT = require('client')
WORKER = require('worker')


def fetch_job(db, job):
    return db.execute('SELECT *,4.0*hits/points AS pi FROM jobs WHERE id=%s', (job,)).fetchone()


@asynccontextmanager
async def lifespan(app):
    migrate()
    yield


app = FastAPI(title='Mini cluster API', lifespan=lifespan)


@app.exception_handler(StarletteHTTPException)
async def http_error(request, exc):
    if exc.status_code == 404:
        message = 'unknown endpoint or job' if request.method == 'GET' else 'unknown endpoint'
        return error(404, message)
    return error(exc.status_code, exc.detail)


@app.post('/jobs')
async def create_job(request: Request, token: dict = Depends(CLIENT)):
    try:
        size = int(request.headers.get('content-length', '0'))
        if not 0 < size <= 8192:
            raise ValueError('Expected JSON body of 1..8192 bytes')
        job = await run_in_threadpool(submit, json.loads(await request.body()))
    except ValueError as exc:
        return error(400, str(exc))
    return reply(201, {'id': job})


@app.delete('/jobs/{job}')
def delete_job(job: str, token: dict = Depends(CLIENT)):
    if not JOB_ID.fullmatch(job):
        return error(404, 'unknown job')
    try:
        state = cancel(int(job))
    except KeyError:
        return error(404, 'unknown job')
    return reply(200, {'state': state})


@app.get('/health')
def health():
    with connect() as db:
        return reply(200, db.execute('SELECT true AS healthy').fetchone())


@app.get('/metrics')
def metrics(token: dict = Depends(CLIENT)):
    with connect() as db:
        return reply(200, db.execute(sql((SQL / 'metrics.sql').read_text())).fetchone())


@app.get('/jobs/{job}')
def get_job(job: str, token: dict = Depends(CLIENT)):
    if not JOB_ID.fullmatch(job):
        return error(404, 'unknown endpoint or job')
    with connect() as db:
        row = fetch_job(db, int(job))
    if row is None:
        return error(404, 'unknown endpoint or job')
    return reply(200, row)


@app.get('/jobs/{job}/attempts')
def job_attempts(job: str, token: dict = Depends(CLIENT)):
    if not JOB_ID.fullmatch(job):
        return error(404, 'unknown endpoint or job')
    with connect() as db:
        if fetch_job(db, int(job)) is None:
            return error(404, 'unknown endpoint or job')
        rows = db.execute(
            'SELECT a.* FROM attempts a JOIN parts p ON p.id=a.part WHERE p.job=%s ORDER BY a.id', (int(job),)
        ).fetchall()
    return reply(200, rows)


@app.get('/jobs/{job}/parts')
def job_parts(job: str, token: dict = Depends(CLIENT)):
    if not JOB_ID.fullmatch(job):
        return error(404, 'unknown endpoint or job')
    with connect() as db:
        if fetch_job(db, int(job)) is None:
            return error(404, 'unknown endpoint or job')
        rows = db.execute('SELECT * FROM parts WHERE job=%s ORDER BY ordinal', (int(job),)).fetchall()
    return reply(200, rows)


@app.post('/auth/tokens')
async def create_token(request: Request, admin: bool = Depends(require_admin)):
    try:
        data = json.loads(await request.body())
        name, role = data['name'], data['role']
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        return error(400, f'ожидается {{name, role}}: {exc}')
    if not isinstance(name, str) or not name:
        return error(400, 'имя токена обязательно')
    try:
        issued = issue(name, role)
    except ValueError as exc:
        return error(400, str(exc))
    except RoleConflict:
        return error(409, 'токен с таким именем уже есть с другой ролью')
    return reply(201, issued)


@app.get('/auth/tokens')
def get_tokens(admin: bool = Depends(require_admin)):
    return reply(200, {'tokens': list_tokens()})


@app.delete('/auth/tokens/{token_id}')
def delete_token(token_id: int, admin: bool = Depends(require_admin)):
    if not revoke(token_id):
        return error(404, 'неизвестный токен')
    return Response(status_code=204)


if __name__ == '__main__':
    uvicorn.run(app, host='0.0.0.0', port=8000)
