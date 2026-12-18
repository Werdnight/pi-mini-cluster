"""Протокол воркера: регистрация, выдача, продление, завершение, чужие попытки."""

import json
import time
import urllib.error
import urllib.request
from typing import Any

from mini_cluster.endpoints import Endpoints
from tests.integration.demo import BASE, api, cmd, issue_token


def work(
    method: str, path: str, body: object | None = None, token: str | None = None
) -> tuple[int, Any]:
    request = urllib.request.Request(
        BASE + path,
        None if body is None else json.dumps(body).encode(),
        method=method,
        headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read()
            return response.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, (json.loads(raw) if raw else None)


def main() -> None:
    worker_token = issue_token('work-test-worker', 'worker')
    other_token = issue_token('work-test-other', 'worker')
    name = 'work-test-worker-1'

    # Регистрация.
    assert work('POST', Endpoints.WORK_REGISTER, {'worker': name, 'capacity': 2}, worker_token)[0] == 200
    # Тот же идентификатор под другим токеном — 409 с подсказкой.
    status, payload = work('POST', Endpoints.WORK_REGISTER, {'worker': name, 'capacity': 2}, other_token)
    assert status == 409, status
    assert 'WORKER_ID' in payload['error']
    # Второй воркер под своим токеном регистрируется штатно.
    assert work('POST', Endpoints.WORK_REGISTER, {'worker': 'work-test-other-1', 'capacity': 2}, other_token)[0] == 200

    cmd('docker', 'compose', 'stop', 'worker')
    try:
        # Пустая очередь — 204.
        assert work('POST', Endpoints.WORK_CLAIM, {'worker': name, 'free': 2}, worker_token)[0] == 204

        # С задачей — 200 с параметрами части.
        job = api(Endpoints.JOBS, {'points': 1000, 'seed': 42, 'chunk': 1000})['id']
        status, part = work('POST', Endpoints.WORK_CLAIM, {'worker': name, 'free': 2}, worker_token)
        assert status == 200, status
        assert part['job'] == job and part['points'] == 1000
        assert part['seed'] >= 0 and part['slots'] == 1 and part['lease'] == 6
        attempt = part['attempt']

        # Продление: своя попытка жива.
        status, renewed = work('POST', Endpoints.WORK_RENEW, {'worker': name, 'attempts': [attempt]}, worker_token)
        assert status == 200 and renewed['alive'] == [attempt] and renewed['gone'] == []

        # Чужой воркер не может закрыть чужую попытку.
        status, _ = work(
            'POST',
            Endpoints.WORK_COMPLETE,
            {'worker': 'work-test-other-1', 'attempt': attempt, 'outcome': 'done', 'hits': 1},
            other_token,
        )
        assert status == 403, status

        # Незарегистрированный идентификатор — нельзя оперировать.
        status, _ = work('POST', Endpoints.WORK_CLAIM, {'worker': 'nobody-here', 'free': 1}, worker_token)
        assert status == 409, status

        # Завершение.
        status, done = work(
            'POST',
            Endpoints.WORK_COMPLETE,
            {'worker': name, 'attempt': attempt, 'outcome': 'done', 'hits': 7},
            worker_token,
        )
        assert status == 200 and done['accepted'] is True

        # Повторное завершение той же попытки — результат уже не публикуется.
        status, again = work(
            'POST',
            Endpoints.WORK_COMPLETE,
            {'worker': name, 'attempt': attempt, 'outcome': 'done', 'hits': 7},
            worker_token,
        )
        assert status == 200 and again['accepted'] is False

        # Исход `expired` воркер не выставляет.
        status, _ = work(
            'POST', Endpoints.WORK_COMPLETE, {'worker': name, 'attempt': attempt, 'outcome': 'expired'}, worker_token
        )
        assert status == 400, status

        # Пульс без попыток — воркер жив.
        status, state = work('GET', f'{Endpoints.WORK_STATUS}?worker={name}', token=worker_token)
        assert status == 200 and state['alive'] is True and state['seen']

        # Задача посчитана.
        deadline = time.monotonic() + 30
        row = api(Endpoints.job(job))
        while time.monotonic() < deadline:
            row = api(Endpoints.job(job))
            if row['state'] == 'done':
                break
            time.sleep(0.1)
        assert row['state'] == 'done', row
    finally:
        cmd('docker', 'compose', 'start', 'worker')

    print('PASS: register, claim, renew, complete, ownership, status')


if __name__ == '__main__':
    main()
