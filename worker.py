"""Воркер: берёт работу у API по HTTP и считает её.

В образе воркера нет ни драйвера базы, ни HTTP-фреймворка: только
стандартная библиотека. База — дело API, воркер видит протокол.
"""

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

from model import count_hits

API_URL = os.getenv('API_URL', 'http://api:8000').rstrip('/')
TOKEN = os.getenv('WORKER_TOKEN', '')
WORKER = os.getenv('WORKER_ID') or socket.gethostname()
SLOTS = int(os.getenv('WORKER_SLOTS', '2'))
RENEW_EVERY = 1.0
POLL = 0.2

# Общее состояние: попытка -> (часть, процесс, труба). Два потока ходят в
# него: один берёт работу, другой следит за уже взятой.
ACTIVE: dict[int, tuple[dict, mp.Process, object]] = {}
LOCK = threading.Lock()
STOP = threading.Event()
# Код возврата: по умолчанию — «работать дальше бессмысленно», по сигналу —
# «остановились как просили».
EXIT_CODE = 1


def on_signal(signum, _frame):
    """Остановиться по SIGTERM или SIGINT.

    Воркер — первый процесс в контейнере, а ядро не применяет к первому
    процессу обычные действия сигналов: без обработчика SIGTERM просто
    игнорировался бы, и контейнер убивали SIGKILL. С обработчиком воркер
    выходит сам, а его попытку API закроет по истёкшей аренде.
    """
    global EXIT_CODE
    EXIT_CODE = 0
    STOP.set()


class AuthFailed(Exception):
    """API не признал токен: работать дальше бессмысленно."""


def call(path, payload=None, method=None, timeout=30):
    """Запрос к API с токеном; None, если ответ без содержимого."""
    request = urllib.request.Request(
        API_URL + path,
        None if payload is None else json.dumps(payload).encode(),
        method=method,
        headers={'Authorization': f'Bearer {TOKEN}', 'Content-Type': 'application/json'},
    )
    cafile = os.getenv('WORKER_CA')
    if cafile and not os.path.exists(cafile):
        raise SystemExit(f'WORKER_CA указывает на несуществующий файл: {cafile}')
    context = ssl.create_default_context(cafile=cafile) if cafile else None
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
            raw = response.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            print(f'токен недействителен или отозван: HTTP {exc.code}', flush=True)
            raise AuthFailed from exc
        raise


def register():
    """Зарегистрировать воркера; ждать API, пока он его примет."""
    while True:
        try:
            call('/work/register', {'worker': WORKER, 'capacity': SLOTS}, 'POST')
            return
        except AuthFailed:
            raise
        except urllib.error.HTTPError as exc:
            if exc.code == 409:
                detail = exc.read().decode('utf-8', 'replace')
                print(f'воркер не зарегистрирован: {detail}', flush=True)
                raise SystemExit(1) from exc
            raise
        except urllib.error.URLError as exc:
            print(f'API недоступен: {exc}', flush=True)
            time.sleep(1)


def compute(pipe, points, seed):
    try:
        pipe.send(count_hits(points, seed))
    finally:
        pipe.close()


def free_slots():
    """Сколько места осталось: сумма слотов занятых частей вычитается."""
    with LOCK:
        return SLOTS - sum(part['slots'] for part, _, _ in ACTIVE.values())


def start_part(part):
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


def complete(attempt, part, proc, pipe):
    """Отдать результат части в API и убрать её из работы."""
    if proc.exitcode == 0 and pipe.poll():
        outcome, hits, detail = 'done', pipe.recv(), None
    else:
        outcome, hits, detail = 'failed', None, f'exit {proc.exitcode}'
    proc.join()
    pipe.close()
    with LOCK:
        ACTIVE.pop(attempt, None)
    payload = {'worker': WORKER, 'attempt': attempt, 'outcome': outcome}
    if hits is not None:
        payload['hits'] = hits
    if detail is not None:
        payload['detail'] = detail
    call('/work/complete', payload, 'POST')


def claim_loop():
    """Брать работу у API и запускать её."""
    while not STOP.is_set():
        free = free_slots()
        if free <= 0:
            time.sleep(POLL)
            continue
        try:
            part = call('/work/claim', {'worker': WORKER, 'free': free}, 'POST')
        except AuthFailed:
            STOP.set()
            return
        except urllib.error.URLError as exc:
            print(f'выдача не удалась: {exc}', flush=True)
            time.sleep(1)
            continue
        if part:
            start_part(part)


def renew():
    """Продлить аренду; потерянные попытки — убить их процессы.

    Пульс идёт и без активных попыток: API считает воркера живым по
    времени последнего пульса, а не по наличию работы.
    """
    with LOCK:
        attempts = list(ACTIVE)
    try:
        state = call('/work/renew', {'worker': WORKER, 'attempts': attempts}, 'POST')
    except AuthFailed:
        STOP.set()
        return
    except urllib.error.URLError as exc:
        print(f'продление не удалось: {exc}', flush=True)
        return
    for attempt in state.get('gone', []):
        with LOCK:
            item = ACTIVE.get(attempt)
        if item:
            print(f'worker={WORKER} attempt={attempt} аренда потеряна', flush=True)
            item[1].terminate()


def supervisor_loop():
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
            except urllib.error.URLError as exc:
                print(f'завершение не удалось: {exc}', flush=True)
        time.sleep(POLL)


def health():
    """Код возврата 0, если воркер жив."""
    try:
        state = call(f'/work/status?worker={WORKER}')
    except (AuthFailed, urllib.error.URLError):
        return 1
    return 0 if state and state.get('alive') else 1


def run():
    if not TOKEN:
        raise SystemExit('WORKER_TOKEN обязателен: попросите у администратора токен роли worker')
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    try:
        register()
    except AuthFailed:
        raise SystemExit(1) from None
    for target in (claim_loop, supervisor_loop):
        threading.Thread(target=target, daemon=True).start()
    STOP.wait()
    raise SystemExit(EXIT_CODE)


if __name__ == '__main__':
    if sys.argv[1:] == ['health']:
        sys.exit(health())
    run()
