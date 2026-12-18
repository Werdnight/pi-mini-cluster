"""Обязательная задача: оценка числа π методом Монте-Карло.

Части считаются независимо с детерминированными seed, итог — по суммарному
числу попаданий и суммарному числу точек (требование уровня 5).
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.tasks.protocol import PartOutcome, PartSpec, derive_seed, register


class MonteCarloPiParams(BaseModel):
    """Параметры задачи — проверяются на стороне приложения (pydantic)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    points: int = Field(
        default=1_000_000,
        ge=1,
        le=10_000_000_000,
        description="Общее число случайных точек",
    )
    seed: int = Field(
        default=42,
        ge=0,
        le=2**63 - 1,
        description="Начальное значение генератора случайных чисел",
    )

    @model_validator(mode="after")
    def _check_sane(self) -> MonteCarloPiParams:
        if self.points < 1:
            raise ValueError("Число точек должно быть положительным")
        return self


@register
class MonteCarloPiHandler:
    kind: str = "monte_carlo.pi"
    title: str = "Оценка числа π (Монте-Карло)"
    description: str = (
        "Точки равномерно бросаются в единственный квадрат; доля попаданий "
        "в четверть окружности приближает π/4. Задача режется на части с "
        "детерминированными seed'ами, итог складывается из частей."
    )
    payload_model: type[BaseModel] = MonteCarloPiParams

    # --- чистые функции протокола ---------------------------------------
    def plan(self, params: BaseModel, *, chunk_points: int) -> tuple[PartSpec, ...]:
        assert isinstance(params, MonteCarloPiParams)
        chunk = max(1, chunk_points)
        specs: list[PartSpec] = []
        remaining = params.points
        index = 0
        while remaining > 0:
            take = min(chunk, remaining)
            specs.append(
                PartSpec(
                    index=index,
                    seed=derive_seed(params.seed, index),
                    weight=take,
                    params={"base_seed": params.seed, "part": index},
                )
            )
            remaining -= take
            index += 1
        return tuple(specs)

    def run_part(self, part: PartSpec) -> PartOutcome:
        rng = random.Random(part.seed)
        random_value = rng.random
        hits = 0
        total = part.weight
        for _ in range(total):
            x = random_value()
            y = random_value()
            if x * x + y * y <= 1.0:
                hits += 1
        return PartOutcome(
            index=part.index,
            metric=hits,
            weight=total,
            detail={"hits": hits, "points": total, "seed": part.seed},
        )

    def combine(self, parts: Sequence[PartOutcome]) -> dict[str, Any]:
        hits = sum(part.metric for part in parts)
        points = sum(part.weight for part in parts)
        estimate = (4.0 * hits / points) if points else 0.0
        return {
            "metric": hits,
            "weight": points,
            "value": estimate,
            "hits": hits,
            "points": points,
            "pi_estimate": estimate,
            "abs_error": abs(estimate - math.pi),
            "parts": len(parts),
        }
