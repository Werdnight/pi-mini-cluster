import hashlib
import random


def validate(data, capacity):
    limits = {
        'points': (1, 10**10),
        'seed': (0, 2**63 - 1),
        'chunk': (1, 10**9),
        'priority': (0, 9),
        'slots': (1, capacity),
    }
    if not isinstance(data, dict) or data.keys() - limits.keys():
        raise ValueError('Expected JSON object with known fields')
    params = {'chunk': 1_000_000, 'priority': 0, 'slots': 1, **data}
    for key, (low, high) in limits.items():
        value = params.get(key)
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f'{key}: expected integer {low}..{high}')
    if params['points'] > params['chunk'] * 10000:
        raise ValueError('At most 10000 parts; increase chunk')
    return params


def partition(points, seed, chunk):
    for index, start in enumerate(range(0, points, chunk)):
        digest = hashlib.sha256(f'{seed}:{index}'.encode()).digest()
        yield min(chunk, points - start), int.from_bytes(digest[:8], 'big') >> 1


def sample(generator, points):
    draw = generator.random
    hits = 0
    for _ in range(points):
        x, y = draw(), draw()
        hits += x * x + y * y <= 1
    return hits


def count_hits(points, seed):
    return sample(random.Random(seed), points)
