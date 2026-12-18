import unittest
from core import Pi


class ProtocolTests(unittest.TestCase):
    def test_replay(self):
        fn = Pi()
        chunks = fn.split({"points": 103, "seed": 0}, 10)
        self.assertEqual([x["points"] for x in chunks], [11] * 3 + [10] * 7)
        self.assertEqual(len(set(tuple(x["seed"]) for x in chunks)), 10)
        outputs = list(map(fn.run, chunks))
        self.assertEqual(outputs, list(map(fn.run, chunks)))
        self.assertEqual(fn.merge(outputs), fn.merge(outputs[::-1]))
        self.assertEqual(fn.merge(outputs)["points"], 103)

    def test_weighted(self):
        self.assertEqual(
            Pi().merge([dict(hits=1, points=1), dict(hits=0, points=3)])["pi"], 1.0
        )

    def test_invalid(self):
        for n in (0, -1, True, 1.4, "20", 2):
            with self.assertRaises(ValueError):
                Pi().split(dict(points=n, seed=0), 3)
