"""Юнит-тесты протокола и обработчиков: без базы и без Docker."""

from __future__ import annotations

import math
import unittest
from pathlib import Path

from pydantic import ValidationError

from app.tasks.handlers import get_handler
from app.tasks.handlers.monte_carlo_pi import MonteCarloPiHandler, MonteCarloPiParams
from app.tasks.handlers.sum_squares import SumSquaresHandler, SumSquaresParams
from app.tasks.protocol import all_handlers, split_range


class BenchmarkQueryTests(unittest.TestCase):
    def test_batch_wall_seconds_converts_interval_to_seconds_before_rounding(self) -> None:
        source = (Path(__file__).parents[1] / "app" / "api" / "routes.py").read_text(encoding="utf-8")
        self.assertIn(
            "round(EXTRACT(EPOCH FROM (max(b.finished_at) - min(b.created_at)))::numeric, 3) AS wall_seconds", source
        )


class ProtocolTests(unittest.TestCase):
    def test_split_range_covers_whole_interval(self) -> None:
        pieces = split_range(0, 10, 4)
        self.assertEqual(pieces, ((0, 3), (4, 7), (8, 10)))

    def test_handlers_registered(self) -> None:
        kinds = {handler.kind for handler in all_handlers()}
        self.assertIn("monte_carlo.pi", kinds)
        self.assertIn("arithmetic.sum_squares", kinds)


class MonteCarloPiTests(unittest.TestCase):
    def test_deterministic_across_runs(self) -> None:
        handler = MonteCarloPiHandler()
        params = MonteCarloPiParams(points=20_000, seed=7)
        first = handler.combine([handler.run_part(part) for part in handler.plan(params, chunk_points=5_000)])
        second = handler.combine([handler.run_part(part) for part in handler.plan(params, chunk_points=5_000)])
        self.assertEqual(first["hits"], second["hits"])
        self.assertEqual(first["points"], 20_000)

    def test_estimate_near_pi(self) -> None:
        handler = MonteCarloPiHandler()
        params = MonteCarloPiParams(points=100_000, seed=42)
        result = handler.combine([handler.run_part(part) for part in handler.plan(params, chunk_points=50_000)])
        self.assertAlmostEqual(result["pi_estimate"], math.pi, delta=0.05)

    def test_invalid_points_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            MonteCarloPiParams(points=0)


class SumSquaresTests(unittest.TestCase):
    def test_split_result_matches_direct_sum(self) -> None:
        handler = SumSquaresHandler()
        params = SumSquaresParams(start=0, end=2_000, modulus=1_000_000_007)
        parts = [handler.run_part(part) for part in handler.plan(params, chunk_points=300)]
        combined = handler.combine(parts)
        expected = sum((value * value) % 1_000_000_007 for value in range(2_001))
        self.assertEqual(combined["sum"], expected)
        self.assertEqual(combined["count"], 2_001)

    def test_registry_returns_handler(self) -> None:
        self.assertEqual(get_handler("arithmetic.sum_squares").kind, "arithmetic.sum_squares")

    def test_invalid_range_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            SumSquaresParams(start=10, end=1)


if __name__ == "__main__":
    unittest.main()
