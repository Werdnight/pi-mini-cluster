import hashlib
import random
from collections.abc import Iterable, Sequence
from typing import Any, cast

from mini_cluster import config
from mini_cluster.tasks import PartInput, PartResult, register


class MonteCarlo:
    key = 'monte_carlo@1'

    def validate(self, raw: object) -> dict[str, Any]:
        if not isinstance(raw, dict):
            raise ValueError('Expected JSON object')
        data = cast(dict[str, Any], raw)
        unknown = data.keys() - {'points', 'seed', 'chunk'}
        if unknown:
            raise ValueError(f'Unknown fields: {", ".join(sorted(str(k) for k in unknown))}')

        def integer(name: str, low: int, high: int) -> int:
            value = data.get(name)
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                raise ValueError(f'{name}: expected integer {low}..{high}')
            return value

        points = integer('points', 1, 10**10)
        seed = integer('seed', 0, 2**63 - 1)
        chunk = integer('chunk', 1, 10**9) if 'chunk' in data else 1_000_000
        if (points + chunk - 1) // chunk > config.MAX_PARTS:
            raise ValueError(f'At most {config.MAX_PARTS} parts; increase chunk')
        return {'points': points, 'seed': seed, 'chunk': chunk}

    def split(self, params: dict[str, Any]) -> Iterable[dict[str, Any]]:
        points = cast(int, params['points'])
        seed = cast(int, params['seed'])
        chunk = cast(int, params['chunk'])
        for count, part_seed in partition(points, seed, chunk):
            yield {'points': count, 'seed': part_seed}

    def compute(self, params: dict[str, Any], part: PartInput) -> dict[str, Any]:
        payload = part['payload']
        return {
            'hits': count_hits(
                cast(int, payload['points']),
                cast(int, payload['seed']),
            )
        }

    def finalize(self, params: dict[str, Any], parts: Sequence[PartResult]) -> dict[str, Any]:
        total = sum(cast(int, part['result']['hits']) for part in parts)
        return {'hits': total, 'pi': pi_string(total, cast(int, params['points']))}


def partition(points: int, seed: int, chunk: int) -> Iterable[tuple[int, int]]:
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


def pi_string(hits: int, points: int) -> str:
    scaled = (8 * hits * 10**12 + points) // (2 * points)
    return f'{scaled // 10**12}.{scaled % 10**12:012d}'


register(MonteCarlo)
