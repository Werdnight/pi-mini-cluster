"""Run from the project directory against a disposable Compose deployment."""

import hashlib
import json
import os
import random
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, cast

from mini_cluster.endpoints import Endpoints

OUT = Path('evidence')
OUT.mkdir(exist_ok=True)
BASE = 'http://127.0.0.1:' + os.getenv('API_PORT', '18763')


def cmd(*args: str, **kw: Any) -> str:
    return cast(
        str,
        subprocess.check_output(args, text=True, encoding='utf-8', errors='replace', **kw).strip(),
    )


def api(path: str, body: object | None = None, method: str | None = None) -> Any:
    req = urllib.request.Request(BASE + path, None if body is None else json.dumps(body).encode(), method=method)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)


def submit(n: int, chunk: int, **extra: int) -> int:
    body: dict[str, Any] = {
        'task': 'monte_carlo@1',
        'params': {'points': n, 'seed': 42, 'chunk': chunk},
    }
    body.update(extra)
    return cast(int, api(Endpoints.JOBS, body)['id'])


def wait(job: int, state: str, timeout: float = 180) -> dict[str, Any]:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        row = cast(dict[str, Any], api(Endpoints.job(job)))
        if row['state'] == state:
            return row
        if row['state'] in ('failed', 'cancelled', 'done'):
            raise AssertionError(row)
        time.sleep(0.15)
    raise TimeoutError(job)


def fetch_all(path: str, limit: int) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    after: int | None = None
    while True:
        sep = '&' if '?' in path else '?'
        url = f'{path}{sep}limit={limit}' + ('' if after is None else f'&after={after}')
        page = cast(dict[str, Any], api(url))
        items.extend(cast(list[dict[str, Any]], page['items']))
        next_after = cast(int | None, page['next_after'])
        if next_after is None:
            return items
        after = next_after


def job_attempts(job: int) -> list[dict[str, Any]]:
    return fetch_all(Endpoints.job_attempts(job), 500)


def job_parts(job: int, full: bool = False) -> list[dict[str, Any]]:
    path = Endpoints.job_parts(job) + ('?full=1' if full else '')
    return fetch_all(path, 20 if full else 1000)


def save(name: str, value: object) -> None:
    (OUT / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def demo() -> None:
    workers = cmd('docker', 'compose', 'ps', '-q', 'worker').splitlines()
    assert len(workers) >= 3
    try:
        api(Endpoints.JOBS, {'task': 'monte_carlo@1', 'params': {'points': -1, 'seed': 42}})
        raise AssertionError('invalid input accepted')
    except urllib.error.HTTPError as e:
        assert e.code == 400
    job = submit(90_000_000, 30_000_000, slots=2)
    wait(job, 'running')
    history = job_attempts(job)
    victim = next(a['worker'] for a in history if a['outcome'] == 'active')
    full_id = next(i for i in workers if i.startswith(victim))
    cmd('docker', 'kill', full_id)
    try:
        row = wait(job, 'done')
        history = job_attempts(job)
        assert {'expired', 'done'} <= {a['outcome'] for a in history}
        assert len({a['worker'] for a in history}) >= 2
        for expired in (a for a in history if a['outcome'] == 'expired'):
            later = [a for a in history if a['part'] == expired['part'] and a['outcome'] == 'done']
            assert len(later) == 1 and later[0]['started'] >= expired['ended']
        all_parts = job_parts(job, full=True)
        parts = [p for p in all_parts if p['kind'] == 'part']
        for i, p in enumerate(parts):
            seed = int.from_bytes(hashlib.sha256(f'42:{i}'.encode()).digest()[:8], 'big') >> 1
            rng = random.Random(seed)
            expected = sum(rng.random() ** 2 + rng.random() ** 2 <= 1 for _ in range(p['payload']['points']))
            assert p['result']['hits'] == expected
        assert sum(p['result']['hits'] for p in parts) == row['result']['hits']
        assert sum(p['payload']['points'] for p in parts) == row['params']['points']
        save('failure.json', dict(job=row, parts=parts, attempts=history, killed=victim))
    finally:
        cmd('docker', 'start', full_id)
    other = submit(400_000_000, 100_000_000)
    wait(other, 'running')
    assert api(Endpoints.job(other), method='DELETE')['state'] == 'cancelled'
    assert api(Endpoints.job(other))['result'] is None
    save('cancel.json', job_attempts(other))
    cmd('docker', 'compose', 'stop', 'worker')
    try:
        low = submit(1_000_000, 1_000_000, priority=0)
        high = submit(1_000_000, 1_000_000, priority=9, slots=2)
        pending = submit(50, 50)
        assert api(Endpoints.job(pending), method='DELETE')['state'] == 'cancelled'
        cmd('docker', 'start', workers[0])
        h = wait(high, 'done')
        low_row = wait(low, 'done')
        assert h['started'] <= low_row['started']
        save('priority.json', dict(high=h, low=low_row, cancelled=api(Endpoints.job(pending))))
    finally:
        cmd('docker', 'compose', 'start', 'worker')
    save('metrics.json', api(Endpoints.METRICS))
    (OUT / 'failure.log').write_text(cmd('docker', 'compose', 'logs', '--no-color', 'worker'), encoding='utf-8')
    print('PASS: invalid input, failover, deterministic aggregation, cancellation, priority', flush=True)


if __name__ == '__main__':
    demo()
