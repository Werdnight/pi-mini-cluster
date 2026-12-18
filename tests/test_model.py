import unittest

from model import count_hits, partition, validate


class ModelTests(unittest.TestCase):
    def test_partition_and_replay(self):
        parts = list(partition(101, 42, 40))
        self.assertEqual([n for n, _ in parts], [40, 40, 21])
        self.assertEqual(len(set(seed for _, seed in parts)), 3)
        self.assertEqual(parts, list(partition(101, 42, 40)))
        self.assertEqual(count_hits(100, 42), 78)

    def test_invalid_inputs(self):
        for data in (
            {'points': -1, 'seed': 1},
            {'points': True, 'seed': 1},
            {'points': 10, 'seed': 1, 'slots': 3},
            {'points': 10},
        ):
            with self.assertRaises(ValueError):
                validate(data, 2)
