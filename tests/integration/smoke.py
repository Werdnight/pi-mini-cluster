"""Дымовой прогон стека: задача считается, цифры сходятся, убитый воркер задачу не теряет.

Запускается против поднятого стека (`docker compose up -d --build --wait`).
Это короткая версия `tests/integration/demo.py`: без отмены, приоритетов и метрик,
но с проверкой, что части считаются независимо и что отказ воркера не
теряет результат.
"""

import hashlib
import random
from typing import Any, cast

from mini_cluster.endpoints import Endpoints
from tests.integration.demo import api, cmd, require_client_token, submit, wait


def expected_hits(parts: list[dict[str, Any]], seed: int) -> int:
    """Пересчёт частей по их seed: ответ обязан совпасть с числом задачи.

    Тот же ключ, что и в `mini_cluster.model.partition`, поэтому пересчёт
    независим от кластера: если числа совпали, значит части считались верно.
    """
    total = 0
    for part in parts:
        digest = hashlib.sha256(f'{seed}:{part["ordinal"]}'.encode()).digest()
        rng = random.Random(int.from_bytes(digest[:8], 'big') >> 1)
        total += sum(rng.random() ** 2 + rng.random() ** 2 <= 1 for _ in range(part['points']))
    return total


def check_result(job: int) -> dict[str, Any]:
    """Число задачи равно сумме частей и пересчёту по seed."""
    row = wait(job, 'done')
    parts = cast(list[dict[str, Any]], api(Endpoints.job_parts(job)))
    assert sum(p['points'] for p in parts) == row['points'], 'части не покрывают задачу'
    assert sum(p['hits'] for p in parts) == row['hits'], 'сумма частей разошлась с числом задачи'
    assert row['hits'] == expected_hits(parts, 42), 'пересчёт по seed разошёлся с числом задачи'
    return row


def smoke() -> None:
    require_client_token()
    assert api(Endpoints.HEALTH)['healthy'], 'api не отвечает'

    # Обычная задача: части считаются независимо, сумма сходится.
    job = submit(2_000_000, 1_000_000)
    check_result(job)

    # Отказ воркера: одна долгая часть, чтобы docker kill гарантированно застал
    # её в работе; после истечения аренды её пересчитает другой воркер с тем же
    # ответом.
    job = submit(10_000_000, 10_000_000)
    wait(job, 'running')
    history = cast(list[dict[str, Any]], api(Endpoints.job_attempts(job)))
    victim = next(a['worker'] for a in history if a['outcome'] == 'active')
    container = next(c for c in cmd('docker', 'compose', 'ps', '-q', 'worker').splitlines() if c.startswith(victim))
    cmd('docker', 'kill', container)
    try:
        check_result(job)
        history = cast(list[dict[str, Any]], api(Endpoints.job_attempts(job)))
        assert 'expired' in {a['outcome'] for a in history}, 'просроченная попытка не зафиксирована'
        assert len({a['worker'] for a in history}) >= 2, 'задачу пересчитал тот же воркер'
    finally:
        # Воркер возвращается: стенд должен остаться таким же, каким был.
        cmd('docker', 'start', container)
    print('PASS: health, deterministic result, worker death does not lose the job', flush=True)


if __name__ == '__main__':
    smoke()
