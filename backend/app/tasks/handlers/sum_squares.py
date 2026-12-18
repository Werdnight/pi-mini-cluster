"""Второй вид задачи — доказательство универсальности протокола.

Сумма квадратов чисел диапазона по модулю M: диапазон режется на части,
каждая часть считается независимо, итог — сумма частей.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.tasks.protocol import PartOutcome, PartSpec, register, split_range


class SumSquaresParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: int = Field(default=0, ge=0, le=10**12, description="Начало диапазона (включительно)")
    end: int = Field(default=10**6, ge=0, le=10**12, description="Конец диапазона (включительно)")
    modulus: int = Field(default=1_000_000_007, ge=2, le=2_000_000_000, description="Модуль")

    @model_validator(mode="after")
    def _range_sane(self) -> SumSquaresParams:
        if self.end < self.start:
            raise ValueError("end должен быть не меньше start")
        if self.end - self.start + 1 > 10**9:
            raise ValueError("Диапазон слишком большой (максимум 1e9 чисел)")
        return self


@register
class SumSquaresHandler:
    kind: str = "arithmetic.sum_squares"
    title: str = "Сумма квадратов по модулю"
    description: str = (
        "Детерминированная CPU-задача: sum(i² mod M) на отрезке [start, end]. "
        "Используется для проверки протокола на другом виде вычислений."
    )
    payload_model: type[BaseModel] = SumSquaresParams

    def plan(self, params: BaseModel, *, chunk_points: int) -> tuple[PartSpec, ...]:
        assert isinstance(params, SumSquaresParams)
        pieces = split_range(params.start, params.end, chunk_points)
        return tuple(
            PartSpec(
                index=index,
                seed=index,
                weight=stop - start + 1,
                params={"start": start, "end": stop, "modulus": params.modulus},
            )
            for index, (start, stop) in enumerate(pieces)
        )

    def run_part(self, part: PartSpec) -> PartOutcome:
        start = int(part.params["start"])
        stop = int(part.params["end"])
        modulus = int(part.params["modulus"])
        total = 0
        for value in range(start, stop + 1):
            total += (value * value) % modulus
        return PartOutcome(
            index=part.index,
            metric=total,
            weight=stop - start + 1,
            detail={"from": start, "to": stop, "modulus": modulus},
        )

    def combine(self, parts: Sequence[PartOutcome]) -> dict[str, Any]:
        total = sum(part.metric for part in parts)
        count = sum(part.weight for part in parts)
        return {
            "metric": total,
            "weight": count,
            "value": float(total),
            "sum": total,
            "count": count,
            "parts": len(parts),
        }
