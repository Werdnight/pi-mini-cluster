import asyncio
import json
import re
import time
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from psycopg.errors import UniqueViolation
from starlette.exceptions import HTTPException as StarletteHTTPException

from auth import RoleConflict, admin_ok, issue, list_tokens, revoke, verify
from db import SQL, connect, migrate, sql
from scheduler import LEASE_SECONDS, cancel, claim, finish, recover, renew, submit

JOB_ID = re.compile(r'[0-9]{1,18}')

# Ожидание выдачи работы: сервер держит запрос, пока есть hope на новую
# часть, и отвечает `204`, когда её не появилось.
CLAIM_WAIT = 5.0
CLAIM_POLL = 0.2
# Порог «воркер жив»: столько секунд без пульса считаем воркер мёртвым.
ALIVE_SECONDS = 6

# Событие «появилась работа»: будит ожидающих выдачу.
WAKE = asyncio.Event()
LOOP = None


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


# Зависимости создаются один раз: так их видно и линтер, и человек.
CLIENT = require('client')
WORKER = require('worker')


async def require_admin(request: Request):
    """Пароль администратора: он выдаёт и отзывает токены."""
    if not admin_ok(request.headers.get('x-admin-password', '')):
        raise HTTPException(401, 'неверный пароль администратора')
    return True


def wake():
    """Разбудить ожидающих выдачу; безопасно из любого потока."""
    if LOOP is None:
        return
    with suppress(RuntimeError):
        LOOP.call_soon_threadsafe(WAKE.set)


def fetch_job(db, job):
    return db.execute('SELECT *,4.0*hits/points AS pi FROM jobs WHERE id=%s', (job,)).fetchone()


async def recovery_loop():
    """Освобождать просроченные попытки и будить ожидающих выдачу."""
    while True:
        try:
            closed = await run_in_threadpool(recover)
            if closed:
                wake()
        except Exception as exc:  # фоновая задача не должна падать
            print(f'recovery failed: {exc}', flush=True)
        await asyncio.sleep(1)


@asynccontextmanager
async def lifespan(app):
    global LOOP
    migrate()
    LOOP = asyncio.get_running_loop()
    task = asyncio.create_task(recovery_loop())
    try:
        yield
    finally:
        task.cancel()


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
    wake()
    return reply(201, {'id': job})


@app.delete('/jobs/{job}')
def delete_job(job: str, token: dict = Depends(CLIENT)):
    if not JOB_ID.fullmatch(job):
        return error(404, 'unknown job')
    try:
        state = cancel(int(job))
    except KeyError:
        return error(404, 'unknown job')
    wake()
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


def worker_row(worker):
    """Строка воркера и её токен; None, если воркер не зарегистрирован."""
    with connect() as db:
        return db.execute('SELECT id,capacity,token_id,seen FROM workers WHERE id=%s', (worker,)).fetchone()


def require_own_worker(worker, token_id):
    """Идентификатор воркера должен принадлежать токену, который пришёл."""
    row = worker_row(worker)
    if row is None:
        raise HTTPException(409, 'воркер не зарегистрирован: сначала POST /work/register')
    if row['token_id'] != token_id:
        raise HTTPException(403, 'идентификатор воркера принадлежит другому токену: задайте WORKER_ID')
    return row


def register_worker(name, capacity, token_id):
    """Зарегистрировать воркера; вернуть (код, тело)."""
    with connect() as db:
        row = db.execute('SELECT id,token_id FROM workers WHERE id=%s FOR UPDATE', (name,)).fetchone()
        if row is None:
            try:
                db.execute(
                    'INSERT INTO workers(id,capacity,token_id) VALUES(%s,%s,%s)',
                    (name, capacity, token_id),
                )
            except UniqueViolation:
                db.rollback()
                return 409, {'error': 'идентификатор воркера занят: задайте WORKER_ID'}
        elif row['token_id'] is None:
            db.execute(
                'UPDATE workers SET capacity=%s,token_id=%s,seen=now() WHERE id=%s',
                (capacity, token_id, name),
            )
        elif row['token_id'] == token_id:
            db.execute('UPDATE workers SET capacity=%s,seen=now() WHERE id=%s', (capacity, name))
        else:
            return 409, {'error': 'идентификатор воркера принадлежит другому токену: задайте WORKER_ID'}
    return 200, {'worker': name, 'capacity': capacity}


def complete_attempt(name, attempt, outcome, hits, detail):
    """Закрыть попытку; вернуть (код, тело)."""
    with connect() as db:
        row = db.execute(
            'SELECT a.id AS attempt,a.worker,a.part,p.job,p.points'
            ' FROM attempts a JOIN parts p ON p.id=a.part WHERE a.id=%s',
            (attempt,),
        ).fetchone()
    if row is None:
        return 404, {'error': 'неизвестная попытка'}
    if row['worker'] != name:
        return 403, {'error': 'попытка принадлежит другому воркеру'}
    if outcome == 'done' and (not isinstance(hits, int) or not 0 <= hits <= row['points']):
        return 400, {'error': 'hits должен быть целым от 0 до числа точек части'}
    part = {'job': row['job'], 'id': row['part'], 'attempt': row['attempt']}
    with connect() as db:
        accepted = finish(db, part, outcome, hits, detail)
    return 200, {'accepted': bool(accepted)}


@app.post('/work/register')
async def work_register(request: Request, token: dict = Depends(WORKER)):
    try:
        data = json.loads(await request.body())
        name, capacity = data['worker'], int(data['capacity'])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        return error(400, f'ожидается {{worker, capacity}}: {exc}')
    if not name or capacity < 1:
        return error(400, 'worker и capacity обязательны')
    status, payload = await run_in_threadpool(register_worker, name, capacity, token['id'])
    return reply(status, payload)


async def watch_disconnect(request: Request, gone: asyncio.Event) -> None:
    """Отметить, что клиент отключился, пока сервер держал запрос.

    Тело запроса уже прочитано, поэтому следующее сообщение от сервера
    соединения — только `http.disconnect`. Событие ставится, и выдача работы
    прекращается: отдавать работу тому, кто её уже не заберёт, незачем.
    """
    try:
        while True:
            message = await request.receive()
            if message.get('type') == 'http.disconnect':
                gone.set()
                return
    except asyncio.CancelledError:
        raise
    except Exception:  # наблюдатель не должен ронять запрос
        gone.set()


@app.post('/work/claim')
async def work_claim(request: Request, token: dict = Depends(WORKER)):
    try:
        data = json.loads(await request.body())
        name, free = data['worker'], int(data['free'])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        return error(400, f'ожидается {{worker, free}}: {exc}')
    await run_in_threadpool(require_own_worker, name, token['id'])
    gone = asyncio.Event()
    watcher = asyncio.create_task(watch_disconnect(request, gone))
    deadline = time.monotonic() + CLAIM_WAIT
    try:
        while True:
            if gone.is_set():
                return Response(status_code=204)
            WAKE.clear()
            part = await run_in_threadpool(claim, name, free)
            if part:
                return reply(
                    200,
                    {
                        'attempt': part['attempt'],
                        'job': part['job'],
                        'part': part['id'],
                        'points': part['points'],
                        'seed': part['seed'],
                        'slots': part['slots'],
                        'lease': LEASE_SECONDS,
                    },
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return Response(status_code=204)
            with suppress(TimeoutError):
                await asyncio.wait_for(WAKE.wait(), timeout=min(CLAIM_POLL, remaining))
    finally:
        watcher.cancel()


@app.post('/work/renew')
async def work_renew(request: Request, token: dict = Depends(WORKER)):
    try:
        data = json.loads(await request.body())
        name = data['worker']
        attempts = [int(a) for a in data.get('attempts', [])]
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        return error(400, f'ожидается {{worker, attempts}}: {exc}')
    await run_in_threadpool(require_own_worker, name, token['id'])
    alive, gone = await run_in_threadpool(renew, name, attempts)
    return reply(200, {'alive': alive, 'gone': gone})


@app.post('/work/complete')
async def work_complete(request: Request, token: dict = Depends(WORKER)):
    try:
        data = json.loads(await request.body())
        name = data['worker']
        attempt = int(data['attempt'])
        outcome = data['outcome']
        hits = data.get('hits')
        detail = data.get('detail')
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        return error(400, f'ожидается {{worker, attempt, outcome}}: {exc}')
    if outcome not in ('done', 'failed'):
        return error(400, 'исход может быть только done или failed')
    await run_in_threadpool(require_own_worker, name, token['id'])
    status, payload = await run_in_threadpool(complete_attempt, name, attempt, outcome, hits, detail)
    if status == 200 and payload.get('accepted') and outcome != 'done':
        wake()
    return reply(status, payload)


@app.get('/work/status')
async def work_status(request: Request, token: dict = Depends(WORKER)):
    name = request.query_params.get('worker', '')
    row = await run_in_threadpool(worker_row, name)
    if row is not None and row['token_id'] != token['id']:
        raise HTTPException(403, 'идентификатор воркера принадлежит другому токену: задайте WORKER_ID')
    alive = bool(row) and row['seen'] > datetime.now(UTC) - timedelta(seconds=ALIVE_SECONDS)
    return reply(200, {'worker': name, 'seen': row['seen'] if row else None, 'alive': alive})


if __name__ == '__main__':
    uvicorn.run(app, host='0.0.0.0', port=8000)
