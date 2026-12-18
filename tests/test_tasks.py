import unittest
from typing import Any, cast

from mini_cluster.tasks import TASKS, PartResult, get_task, register
from mini_cluster.tasks.monte_carlo import (
    MonteCarlo,
    count_hits,
    partition,
    pi_string,
)


class RegistryTests(unittest.TestCase):
    def test_builtin_task_is_registered(self) -> None:
        task = get_task('monte_carlo@1')
        self.assertIsInstance(task, MonteCarlo)
        self.assertIs(TASKS['monte_carlo@1'], task)

    def test_unknown_task(self) -> None:
        with self.assertRaises(ValueError):
            get_task('unknown@1')

    def test_register_validation(self) -> None:
        class BadKey:
            key = 'Bad-Key'

            def validate(self, raw: object) -> dict[str, Any]:
                return {}

            def split(self, params: dict[str, Any]) -> list[dict[str, Any]]:
                return []

            def compute(self, params: dict[str, Any], part: dict[str, Any]) -> dict[str, Any]:
                return {}

            def finalize(self, params: dict[str, Any], parts: list[dict[str, Any]]) -> dict[str, Any]:
                return {}

        with self.assertRaises(ValueError):
            register(BadKey)

        class Incomplete:
            key = 'test_incomplete_temp@1'

        with self.assertRaises(ValueError):
            register(Incomplete)

        class Good:
            key = 'test_temp_ok@1'

            def validate(self, raw: object) -> dict[str, Any]:
                return {}

            def split(self, params: dict[str, Any]) -> list[dict[str, Any]]:
                return []

            def compute(self, params: dict[str, Any], part: dict[str, Any]) -> dict[str, Any]:
                return {}

            def finalize(self, params: dict[str, Any], parts: list[dict[str, Any]]) -> dict[str, Any]:
                return {}

        register(Good)
        try:
            with self.assertRaises(ValueError):
                register(Good)
            self.assertIsInstance(get_task('test_temp_ok@1'), Good)
        finally:
            del TASKS['test_temp_ok@1']

    def test_key_format_rejects_leading_zero_and_long_names(self) -> None:
        keys = ['name@0', 'name@01', 'a' * 49 + '@1', 'Name@1']
        for key in keys:
            with self.subTest(key=key):
                cls = type('T', (), {'key': key})
                with self.assertRaises(ValueError):
                    register(cls)


class MonteCarloTests(unittest.TestCase):
    def setUp(self) -> None:
        self.task = MonteCarlo()

    def test_validate_normalizes_defaults(self) -> None:
        self.assertEqual(
            self.task.validate({'points': 10, 'seed': 0}),
            {'points': 10, 'seed': 0, 'chunk': 1_000_000},
        )
        self.assertEqual(
            self.task.validate({'points': 10**10, 'seed': 2**63 - 1, 'chunk': 10**6}),
            {'points': 10**10, 'seed': 2**63 - 1, 'chunk': 10**6},
        )

    def test_validate_rejects_bad_values(self) -> None:
        bad: list[object] = [
            [],
            {'points': 1},
            {'seed': 1},
            {'points': -1, 'seed': 1},
            {'points': True, 'seed': 1},
            {'points': 1.0, 'seed': 1},
            {'points': 1, 'seed': -1},
            {'points': 1, 'seed': 1, 'chunk': 0},
            {'points': 1, 'seed': 1, 'extra': 1},
            {'points': 10**10 + 1, 'seed': 1},
            {'points': 10**8, 'seed': 1, 'chunk': 1},
        ]
        for data in bad:
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.task.validate(data)

    def test_partition_and_replay(self) -> None:
        parts = list(partition(101, 42, 40))
        self.assertEqual([n for n, _ in parts], [40, 40, 21])
        self.assertEqual(len({seed for _, seed in parts}), 3)
        self.assertEqual(parts, list(partition(101, 42, 40)))
        self.assertEqual(count_hits(100, 42), 78)

    def test_compute_and_finalize(self) -> None:
        params = self.task.validate({'points': 101, 'seed': 42, 'chunk': 40})
        payloads = list(self.task.split(params))
        results: list[PartResult] = [
            {'ordinal': i, 'payload': p, 'result': self.task.compute(params, {'ordinal': i, 'payload': p})}
            for i, p in enumerate(payloads)
        ]
        final = self.task.finalize(params, results)
        total = sum(cast(int, r['result']['hits']) for r in results)
        self.assertEqual(final, {'hits': total, 'pi': pi_string(total, 101)})

    def test_pi_string_format(self) -> None:
        self.assertEqual(pi_string(0, 10), '0.000000000000')
        self.assertEqual(pi_string(1, 1), '4.000000000000')
        self.assertEqual(pi_string(78, 100), '3.120000000000')
        self.assertEqual(pi_string(1, 3), '1.333333333333')
        self.assertEqual(pi_string(1, 6), '0.666666666667')
        self.assertEqual(pi_string(1, 2), '2.000000000000')


if __name__ == '__main__':
    unittest.main()
