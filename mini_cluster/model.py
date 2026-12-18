import hashlib
import random
from collections.abc import Iterator
from typing import cast

from mini_cluster.types import JobParams


def validate(data: object, capacity: int) -> JobParams:
    limits: dict[str, tuple[int, int]] = {
        'points': (1, 10**10),
        'seed': (0, 2**63 - 1),
        'chunk': (1, 10**9),
        'priority': (0, 9),
        'slots': (1, capacity),
    }
    if not isinstance(data, dict):
        raise ValueError('Expected JSON object with known fields')
    raw = cast(dict[str, object], data)
    if raw.keys() - limits.keys():
        raise ValueError('Expected JSON object with known fields')
    params = cast(dict[str, object], {'chunk': 1_000_000, 'priority': 0, 'slots': 1})
    params.update(raw)
    values: dict[str, int] = {}
    for key, (low, high) in limits.items():
        value = params.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ValueError(f'{key}: expected integer {low}..{high}')
        values[key] = value
    if values['points'] > values['chunk'] * 10000:
        raise ValueError('At most 10000 parts; increase chunk')
    return JobParams(
        points=values['points'],
        seed=values['seed'],
        chunk=values['chunk'],
        priority=values['priority'],
        slots=values['slots'],
    )


def partition(points: int, seed: int, chunk: int) -> Iterator[tuple[int, int]]:
    for index, start in enumerate(range(0, points, chunk)):
        digest = hashlib.sha256(f'{seed}:{index}'.encode()).digest()
        yield min(chunk, points - start), int.from_bytes(digest[:8], 'big') >> 1


def sample(generator: random.Random, points: int) -> int:
    draw = generator.random
    hits = 0
    for _ in range(points):
        x, y = draw(), draw()
        hits += x * x + y * y <= 1
    return hits


def count_hits(points: int, seed: int) -> int:
    return sample(random.Random(seed), points)
