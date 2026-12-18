import unittest

from mini_cluster.model import count_hits, partition, validate


class ModelTests(unittest.TestCase):
    def test_partition_and_replay(self) -> None:
        parts = list(partition(101, 42, 40))
        self.assertEqual([n for n, _ in parts], [40, 40, 21])
        self.assertEqual(len(set(seed for _, seed in parts)), 3)
        self.assertEqual(parts, list(partition(101, 42, 40)))
        self.assertEqual(count_hits(100, 42), 78)

    def test_invalid_inputs(self) -> None:
        cases: list[object] = [
            {'points': -1, 'seed': 1},
            {'points': True, 'seed': 1},
            {'points': 10, 'seed': 1, 'slots': 3},
            {'points': 10},
        ]
        for data in cases:
            with self.assertRaises(ValueError):
                validate(data, 2)
