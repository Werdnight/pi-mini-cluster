"""Воркер: берёт работу у API по HTTP и считает её.

В образе воркера нет ни драйвера базы, ни HTTP-фреймворка: только
стандартная библиотека. База — дело API, воркер видит протокол.
"""

from __future__ import annotations

import http.client
import json
import multiprocessing as mp
import os
import signal
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from multiprocessing.connection import _ConnectionBase
from types import FrameType
from typing import Any
from urllib.parse import quote

from mini_cluster.endpoints import Endpoints
from mini_cluster.model import count_hits

API_URL = os.getenv('API_URL', 'http://api:8000').rstrip('/')
TOKEN = os.getenv('WORKER_TOKEN', '')
WORKER = os.getenv('WORKER_ID') or socket.gethostname()
SLOTS = int(os.getenv('WORKER_SLOTS', '2'))
RENEW_EVERY = 1.0
POLL = 0.2

# Сетевые сбои. urllib оборачивает в URLError только сам запрос: таймаут
# чтения ответа поднимается как TimeoutError, а разрыв соединения — как
# RemoteDisconnected. Это OSError, но не URLError, поэтому «узкий» перечень
# исключений пропускал их мимо: поток воркера умирал, а контейнер оставался
# «здоровым» и просто переставал брать работу.
TRANSPORT_ERRORS = (OSError, http.client.HTTPException, ValueError)

# Контекст TLS строится один раз: файл CA читается и разбирается при каждом
# запросе заново, а запросов много — по одному на выдачу, продление и сдачу.
CA_FILE = os.getenv('WORKER_CA', '')
TLS_CONTEXT: ssl.SSLContext | None = None
if CA_FILE:
    if not os.path.exists(CA_FILE):
        raise SystemExit(f'WORKER_CA указывает на несуществующий файл: {CA_FILE}')
    TLS_CONTEXT = ssl.create_default_context(cafile=CA_FILE)

# Общее состояние: попытка -> (часть, процесс, труба). Два потока ходят в
# него: один берёт работу, другой следит за уже взятой.
ACTIVE: dict[int, tuple[dict[str, Any], mp.Process, _ConnectionBase[Any, Any]]] = {}
LOCK = threading.Lock()
STOP = threading.Event()
# Код возврата: по умолчанию — «работать дальше бессмысленно», по сигналу —
# «остановились как просили».
EXIT_CODE = 1


class AuthFailed(Exception):
    """API не признал токен: работать дальше бессмысленно."""


def on_signal(signum: int, _frame: FrameType | None) -> None:
    """Остановиться по SIGTERM или SIGINT.

    Воркер — первый процесс в контейнере, а ядро не применяет к первому
    процессу обычные действия сигналов: без обработчика SIGTERM просто
    игнорировался бы, и контейнер убивали SIGKILL. С обработчиком воркер
    выходит сам, а его попытку API закроет по истёкшей аренде.
    """
    global EXIT_CODE
    EXIT_CODE = 0
    STOP.set()


def call(path: str, payload: object | None = None, method: str | None = None, timeout: float = 30) -> Any:
    """Запрос к API с токеном; None, если ответ без содержимого."""
    request = urllib.request.Request(
        API_URL + path,
        None if payload is None else json.dumps(payload).encode(),
        method=method,
        headers={'Authorization': f'Bearer {TOKEN}', 'Content-Type': 'application/json'},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=TLS_CONTEXT) as response:
            raw = response.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            print(f'токен недействителен или отозван: HTTP {exc.code}', flush=True)
            raise AuthFailed from exc
        raise


def register() -> None:
    """Зарегистрировать воркера; ждать API, пока он его примет.

    Постоянная ошибка (занятый идентификатор, ёмкость не принята) —
    это стоп: ждать тут нечего. Остальное — временное: ждём и пробуем
    снова, чтобы минутная заминка в API не убила воркера.
    """
    global SLOTS
    while True:
        try:
            state = call(Endpoints.WORK_REGISTER, {'worker': WORKER, 'capacity': SLOTS}, 'POST')
        except AuthFailed:
            raise
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode('utf-8', 'replace')
            if exc.code in (400, 409):
                print(f'воркер не зарегистрирован: {detail}', flush=True)
                raise SystemExit(1) from exc
            print(f'регистрация не удалась: HTTP {exc.code} {detail}', flush=True)
            time.sleep(1)
            continue
        except TRANSPORT_ERRORS as exc:
            print(f'регистрация не удалась: {exc}', flush=True)
            time.sleep(1)
            continue
        if state:
            allowed = int(state.get('capacity', SLOTS))
            if allowed < SLOTS:
                print(f'сервер ограничил ёмкость до {allowed} слотов', flush=True)
                # Локальная модель ёмкости должна совпадать с серверной:
                # иначе воркер просит больше слотов, чем ему дадут.
                SLOTS = allowed
        return


def compute(pipe: _ConnectionBase[Any, Any], points: int, seed: int) -> None:
    try:
        pipe.send(count_hits(points, seed))
    finally:
        pipe.close()


def free_slots() -> int:
    """Сколько места осталось: сумма слотов занятых частей вычитается."""
    with LOCK:
        return SLOTS - sum(part['slots'] for part, _, _ in ACTIVE.values())


def start_part(part: dict[str, Any]) -> None:
    """Запустить дочерний процесс над частью."""
    pipe, sender = mp.Pipe(duplex=False)
    proc = mp.Process(target=compute, args=(sender, part['points'], part['seed']), daemon=True)
    proc.start()
    sender.close()
    with LOCK:
        ACTIVE[part['attempt']] = (part, proc, pipe)
    print(
        f'worker={WORKER} job={part["job"]} part={part["part"]} attempt={part["attempt"]}',
        flush=True,
    )


def complete(attempt: int, part: dict[str, Any], proc: mp.Process, pipe: _ConnectionBase[Any, Any]) -> None:
    """Отдать результат части в API и убрать её из работы."""
    if proc.exitcode == 0 and pipe.poll():
        outcome, hits, detail = 'done', pipe.recv(), None
    else:
        outcome, hits, detail = 'failed', None, f'exit {proc.exitcode}'
    proc.join()
    pipe.close()
    with LOCK:
        ACTIVE.pop(attempt, None)
    payload: dict[str, Any] = {'worker': WORKER, 'attempt': attempt, 'outcome': outcome}
    if hits is not None:
        payload['hits'] = hits
    if detail is not None:
        payload['detail'] = detail
    call(Endpoints.WORK_COMPLETE, payload, 'POST')


def claim_loop() -> None:
    """Брать работу у API и запускать её."""
    while not STOP.is_set():
        free = free_slots()
        if free <= 0:
            time.sleep(POLL)
            continue
        try:
            part = call(Endpoints.WORK_CLAIM, {'worker': WORKER, 'free': free}, 'POST')
        except AuthFailed:
            STOP.set()
            return
        except urllib.error.HTTPError as exc:
            # Ошибка API — не повод умирать: ждём и берём работу снова.
            print(f'выдача не удалась: HTTP {exc.code}', flush=True)
            time.sleep(1)
            continue
        except TRANSPORT_ERRORS as exc:
            print(f'выдача не удалась: {exc}', flush=True)
            time.sleep(1)
            continue
        if part:
            start_part(part)


def renew() -> None:
    """Продлить аренду; потерянные попытки — убить их процессы.

    Пульс идёт и без активных попыток: API считает воркера живым по
    времени последнего пульса, а не по наличию работы.
    """
    with LOCK:
        attempts = list(ACTIVE)
    try:
        state = call(Endpoints.WORK_RENEW, {'worker': WORKER, 'attempts': attempts}, 'POST')
    except AuthFailed:
        STOP.set()
        return
    except urllib.error.HTTPError as exc:
        print(f'продление не удалось: HTTP {exc.code}', flush=True)
        return
    except TRANSPORT_ERRORS as exc:
        print(f'продление не удалось: {exc}', flush=True)
        return
    for attempt in (state or {}).get('gone', []):
        with LOCK:
            item = ACTIVE.get(attempt)
        if item:
            print(f'worker={WORKER} attempt={attempt} аренда потеряна', flush=True)
            item[1].terminate()


def supervisor_loop() -> None:
    """Следить за дочерними процессами и продлевать аренду раз в секунду."""
    last = 0.0
    while not STOP.is_set():
        now = time.monotonic()
        if now - last >= RENEW_EVERY:
            last = now
            renew()
        with LOCK:
            items = list(ACTIVE.items())
        for attempt, (part, proc, pipe) in items:
            if proc.is_alive():
                continue
            try:
                complete(attempt, part, proc, pipe)
            except AuthFailed:
                STOP.set()
                return
            except urllib.error.HTTPError as exc:
                print(f'завершение не удалось: HTTP {exc.code}', flush=True)
            except TRANSPORT_ERRORS as exc:
                print(f'завершение не удалось: {exc}', flush=True)
        time.sleep(POLL)


def health() -> int:
    """Код возврата 0, если воркер жив."""
    try:
        state = call(f'{Endpoints.WORK_STATUS}?worker={quote(WORKER, safe="")}')
    except (AuthFailed, *TRANSPORT_ERRORS):
        return 1
    return 0 if state and state.get('alive') else 1


def guarded(target: Callable[[], None]) -> None:
    """Не дать потоку умереть молча.

    Поток воркера — демон: если он падает, контейнер остаётся «здоровым»,
    а работа перестаёт браться. Поэтому любая неожиданная ошибка — пауза и
    попытка снова, а не тишина.
    """
    while not STOP.is_set():
        try:
            target()
            return
        except AuthFailed:
            STOP.set()
            return
        except Exception as exc:
            print(f'поток воркера упал: {exc!r} — перезапуск', flush=True)
            time.sleep(1)


def run() -> None:
    if not TOKEN:
        raise SystemExit('WORKER_TOKEN обязателен: попросите у администратора токен роли worker')
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    try:
        register()
    except AuthFailed:
        raise SystemExit(1) from None
    for target in (claim_loop, supervisor_loop):
        threading.Thread(target=guarded, args=(target,), daemon=True).start()
    STOP.wait()
    raise SystemExit(EXIT_CODE)


if __name__ == '__main__':
    if sys.argv[1:] == ['health']:
        sys.exit(health())
    run()
