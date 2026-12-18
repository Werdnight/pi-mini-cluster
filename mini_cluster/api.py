import asyncio
import json
import re
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from psycopg.errors import UniqueViolation
from starlette.exceptions import HTTPException as StarletteHTTPException

from mini_cluster.auth import AlreadyExists, RoleConflict, admin_ok, issue, list_tokens, revoke, verify
from mini_cluster.db import MAX_SLOTS, QUERIES, DbConnection, connect, migrate, sql
from mini_cluster.endpoints import Endpoints
from mini_cluster.scheduler import LEASE_SECONDS, cancel, claim, finish, recover, renew, submit
from mini_cluster.types import AttemptOutcome, PartRef

JOB_ID: re.Pattern[str] = re.compile(r'[0-9]{1,18}')

# Ожидание выдачи работы: сервер держит запрос, пока есть hope на новую
# часть, и отвечает `204`, когда её не появилось.
CLAIM_WAIT = 5.0
CLAIM_POLL = 0.2
# Порог «воркер жив»: столько секунд без пульса считаем воркер мёртвым.
ALIVE_SECONDS = 6
# Предел тела запроса: тело читается целиком, но не больше этого числа байт.
BODY_LIMIT = 8192

# Подбор пароля администратора ограничен: пять неудач подряд — минута
# тишины для этого клиента. Считает ключ: за Caddy в X-Forwarded-For стоит
# адрес настоящего клиента, без Caddy — адрес соседа по сети.
ADMIN_WINDOW = 60.0
ADMIN_MAX_FAILURES = 5
ADMIN_MAX_CLIENTS = 1024
ADMIN_FAILURES: dict[str, list[float]] = {}

# Событие «появилась работа»: будит ожидающих выдачу.
WAKE = asyncio.Event()
LOOP: asyncio.AbstractEventLoop | None = None


def reply(status: int, data: object) -> Response:
    return Response(json.dumps(data, default=str), status_code=status, media_type='application/json')


def error(status: int, message: str) -> Response:
    return reply(status, {'error': message})


async def read_json(request: Request, limit: int = BODY_LIMIT) -> Any:
    """Тело запроса, разобранное как JSON.

    Ограничение проверяется по ходу чтения, а не по заголовку Content-Length:
    заголовок клиент объявляет сам, тело может прийти частями, а объявленное
    «Content-Length: 10» ничего не мешает прислать десять мегабайт.
    """
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            raise ValueError(f'Expected JSON body of 1..{limit} bytes')
    if not body:
        raise ValueError(f'Expected JSON body of 1..{limit} bytes')
    return json.loads(body)


def require(*roles: str) -> Callable[[Request], Awaitable[dict[str, Any]]]:
    """Токен из заголовка Authorization; роль проверяется по эндпоинту.

    Токена нет или он недействителен — 401: клиенту нужно выпустить новый.
    Токен настоящий, но роль не та — 403: выпускать другой не поможет.
    """

    async def dependency(request: Request) -> dict[str, Any]:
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


def client_key(request: Request) -> str:
    """Ключ клиента для ограничения попыток входа."""
    forwarded = request.headers.get('x-forwarded-for', '')
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.client.host if request.client else 'unknown'


async def require_admin(request: Request) -> bool:
    """Пароль администратора: он выдаёт и отзывает токены.

    Неудачные попытки считаются по клиенту: без этого пароль можно было бы
    подбирать с периметра безнаказанно.
    """
    key = client_key(request)
    now = time.monotonic()
    failures = [t for t in ADMIN_FAILURES.get(key, []) if now - t < ADMIN_WINDOW]
    if len(failures) >= ADMIN_MAX_FAILURES:
        raise HTTPException(429, 'слишком много неудачных попыток: попробуйте через минуту')
    if not admin_ok(request.headers.get('x-admin-password', '')):
        ADMIN_FAILURES[key] = failures + [now]
        while len(ADMIN_FAILURES) > ADMIN_MAX_CLIENTS:
            ADMIN_FAILURES.pop(next(iter(ADMIN_FAILURES)))
        raise HTTPException(401, 'неверный пароль администратора')
    ADMIN_FAILURES.pop(key, None)
    return True


def wake() -> None:
    """Разбудить ожидающих выдачу; безопасно из любого потока."""
    if LOOP is None:
        return
    with suppress(RuntimeError):
        LOOP.call_soon_threadsafe(WAKE.set)


def fetch_job(db: DbConnection, job: int) -> dict[str, Any] | None:
    return db.execute('SELECT *,4.0*hits/points AS pi FROM jobs WHERE id=%s', (job,)).fetchone()


async def recovery_loop() -> None:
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
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    global LOOP
    migrate()
    LOOP = asyncio.get_running_loop()
    task = asyncio.create_task(recovery_loop())
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(title='Mini cluster API', lifespan=lifespan, redoc_url=None)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException) -> Response:
    if exc.status_code == 404:
        message = 'unknown endpoint or job' if request.method == 'GET' else 'unknown endpoint'
        return error(404, message)
    return error(exc.status_code, str(exc.detail))


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> Response:
    """Ошибки проверки параметров — в общей обёртке, как и остальные."""
    return error(422, 'неверные параметры запроса')


@app.post(Endpoints.JOBS)
async def create_job(request: Request, token: dict[str, Any] = Depends(CLIENT)) -> Response:
    try:
        job = await run_in_threadpool(submit, await read_json(request))
    except ValueError as exc:
        return error(400, str(exc))
    wake()
    return reply(201, {'id': job})


@app.delete(Endpoints.JOB)
def delete_job(job: str, token: dict[str, Any] = Depends(CLIENT)) -> Response:
    if not JOB_ID.fullmatch(job):
        return error(404, 'unknown job')
    try:
        state = cancel(int(job))
    except KeyError:
        return error(404, 'unknown job')
    wake()
    return reply(200, {'state': state})


@app.get(Endpoints.HEALTH)
def health() -> Response:
    with connect() as db:
        return reply(200, db.execute('SELECT true AS healthy').fetchone())


@app.get(Endpoints.METRICS)
def metrics(token: dict[str, Any] = Depends(CLIENT)) -> Response:
    with connect() as db:
        return reply(200, db.execute(sql((QUERIES / 'metrics.sql').read_text(encoding='utf-8'))).fetchone())


@app.get(Endpoints.JOB)
def get_job(job: str, token: dict[str, Any] = Depends(CLIENT)) -> Response:
    if not JOB_ID.fullmatch(job):
        return error(404, 'unknown endpoint or job')
    with connect() as db:
        row = fetch_job(db, int(job))
    if row is None:
        return error(404, 'unknown endpoint or job')
    return reply(200, row)


@app.get(Endpoints.JOB_ATTEMPTS)
def job_attempts(job: str, token: dict[str, Any] = Depends(CLIENT)) -> Response:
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
def job_parts(job: str, token: dict[str, Any] = Depends(CLIENT)) -> Response:
    if not JOB_ID.fullmatch(job):
        return error(404, 'unknown endpoint or job')
    with connect() as db:
        if fetch_job(db, int(job)) is None:
            return error(404, 'unknown endpoint or job')
        rows = db.execute('SELECT * FROM parts WHERE job=%s ORDER BY ordinal', (int(job),)).fetchall()
    return reply(200, rows)


@app.post(Endpoints.AUTH_TOKENS)
async def create_token(request: Request, admin: bool = Depends(require_admin)) -> Response:
    try:
        data = await read_json(request)
        name, role = data['name'], data['role']
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        return error(400, f'ожидается {{name, role}}: {exc}')
    if not isinstance(name, str) or not name:
        return error(400, 'имя токена обязательно')
    try:
        issued = issue(name, role)
    except ValueError as exc:
        return error(400, str(exc))
    except RoleConflict:
        return error(409, 'токен с таким именем уже есть с другой ролью')
    except AlreadyExists:
        return error(409, 'токен с таким именем уже выпущен: повторите выпуск')
    return reply(201, issued)


@app.get(Endpoints.AUTH_TOKENS)
def get_tokens(admin: bool = Depends(require_admin)) -> Response:
    return reply(200, {'tokens': list_tokens()})


@app.delete(Endpoints.AUTH_TOKEN)
def delete_token(token_id: int, admin: bool = Depends(require_admin)) -> Response:
    # Отзыв идемпотентен: повторный отзыв уже отозванного токена — тоже 204.
    if revoke(token_id) == 'missing':
        return error(404, 'неизвестный токен')
    return Response(status_code=204)


def worker_row(worker: str) -> dict[str, Any] | None:
    """Строка воркера и её токен; None, если воркер не зарегистрирован."""
    with connect() as db:
        return db.execute('SELECT id,capacity,token_id,seen FROM workers WHERE id=%s', (worker,)).fetchone()


def require_own_worker(worker: str, token_id: int) -> dict[str, Any]:
    """Идентификатор воркера должен принадлежать токену, который пришёл."""
    row = worker_row(worker)
    if row is None:
        raise HTTPException(409, 'воркер не зарегистрирован: сначала POST /work/register')
    if row['token_id'] != token_id:
        raise HTTPException(403, 'идентификатор воркера принадлежит другому токену: задайте WORKER_ID')
    return row


def register_worker(name: str, capacity: int, token_id: int) -> tuple[int, dict[str, Any]]:
    """Зарегистрировать воркера; вернуть (код, тело).

    Ёмкость сверху ограничена сервером: воркер не может объявить себя
    вместительнее, чем готов дать API, иначе один токен забирал бы всю
    очередь.
    """
    capacity = min(capacity, MAX_SLOTS)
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
                'UPDATE workers SET capacity=%s,token_id=%s,seen=clock_timestamp() WHERE id=%s',
                (capacity, token_id, name),
            )
        elif row['token_id'] == token_id:
            db.execute('UPDATE workers SET capacity=%s,seen=clock_timestamp() WHERE id=%s', (capacity, name))
        else:
            return 409, {'error': 'идентификатор воркера принадлежит другому токену: задайте WORKER_ID'}
    return 200, {'worker': name, 'capacity': capacity}


def complete_attempt(
    name: str, attempt: int, outcome: str, hits: int | None, detail: str | None
) -> tuple[int, dict[str, Any]]:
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
    if outcome == 'done' and (isinstance(hits, bool) or not isinstance(hits, int) or not 0 <= hits <= row['points']):
        return 400, {'error': 'hits должен быть целым от 0 до числа точек части'}
    part = PartRef(job=row['job'], id=row['part'], attempt=row['attempt'])
    # Чтение попытки и её закрытие — разные транзакции. Это безопасно:
    # `finish` закрывает попытку под тем же условием (`outcome='active'` и
    # непросроченная аренда), поэтому чужой результат не пройдёт.
    with connect() as db:
        accepted = finish(db, part, cast(AttemptOutcome, outcome), hits, detail)
    return 200, {'accepted': bool(accepted)}


@app.post(Endpoints.WORK_REGISTER)
async def work_register(request: Request, token: dict[str, Any] = Depends(WORKER)) -> Response:
    try:
        data = await read_json(request)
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


@app.post(Endpoints.WORK_CLAIM)
async def work_claim(request: Request, token: dict[str, Any] = Depends(WORKER)) -> Response:
    try:
        data = await read_json(request)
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
            try:
                part = await run_in_threadpool(claim, name, free)
            except LookupError:
                # Воркер исчез между проверкой и взятием: это не поломка
                # сервера, а «сначала зарегистрируйся».
                raise HTTPException(409, 'воркер не зарегистрирован: сначала POST /work/register') from None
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
        with suppress(asyncio.CancelledError):
            await watcher


@app.post(Endpoints.WORK_RENEW)
async def work_renew(request: Request, token: dict[str, Any] = Depends(WORKER)) -> Response:
    try:
        data = await read_json(request)
        name = data['worker']
        attempts = [int(a) for a in data.get('attempts', [])]
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        return error(400, f'ожидается {{worker, attempts}}: {exc}')
    await run_in_threadpool(require_own_worker, name, token['id'])
    alive, gone = await run_in_threadpool(renew, name, attempts)
    return reply(200, {'alive': alive, 'gone': gone})


@app.post(Endpoints.WORK_COMPLETE)
async def work_complete(request: Request, token: dict[str, Any] = Depends(WORKER)) -> Response:
    try:
        data = await read_json(request)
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


@app.get(Endpoints.WORK_STATUS)
async def work_status(request: Request, token: dict[str, Any] = Depends(WORKER)) -> Response:
    name = request.query_params.get('worker', '')
    row = await run_in_threadpool(worker_row, name)
    if row is not None and row['token_id'] != token['id']:
        raise HTTPException(403, 'идентификатор воркера принадлежит другому токену: задайте WORKER_ID')
    alive = bool(row) and row['seen'] > datetime.now(UTC) - timedelta(seconds=ALIVE_SECONDS)
    return reply(200, {'worker': name, 'seen': row['seen'] if row else None, 'alive': alive})


if __name__ == '__main__':
    uvicorn.run(app, host='0.0.0.0', port=8000)
