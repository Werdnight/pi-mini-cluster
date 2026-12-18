"""Универсальный протокол задач кластера.

Чтобы распараллелить ЛЮБУЮ задачу, достаточно реализовать четыре чистые
функции интерфейса :class:`TaskHandler` и зарегистрировать обработчик
декоратором :func:`register`:

* ``validate(payload)``   — проверка параметров (pydantic), понятные ошибки;
* ``plan(params, chunk)``— детерминированное разбиение на части (seed'ы);
* ``run_part(part)``      — чистое вычисление одной части (CPU-bound);
* ``combine(parts)``      — свёртка частей в итог без повторного учёта.

Диспетчер, очередь, повторы, отмена и сборка результата от вида задачи
не зависят — они работают только с этим протоколом.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, overload, runtime_checkable

from pydantic import BaseModel

# ----------------------------------------------------------------- детерминизм
MASK64 = (1 << 64) - 1
GOLDEN = 0x9E3779B97F4A7C15


def splitmix64(value: int) -> int:
    """Невозвратный 64-битный миксер (public domain, J. Splitt)."""
    value = (value + GOLDEN) & MASK64
    value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & MASK64
    value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & MASK64
    return (value ^ (value >> 31)) & MASK64


def derive_seed(base_seed: int, index: int) -> int:
    """Детерминированный seed части номер ``index`` из базового seed.

    Одинаковые параметры + seed + реализация дают одинаковые результаты
    даже после распределения частей по разным воркерам.

    Результат зажимается до 63 бит: колонка seed в PostgreSQL — BIGINT.
    """
    return splitmix64((base_seed ^ ((index + 1) * GOLDEN)) & MASK64) & ((1 << 63) - 1)


# ------------------------------------------------------------- значения протокола
@dataclass(frozen=True)
class PartSpec:
    """Описание одной части: что считать и с каким seed."""

    index: int
    seed: int
    weight: int
    params: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PartOutcome:
    """Результат одной части: накопитель (metric) и объём (weight)."""

    index: int
    metric: int
    weight: int
    detail: Mapping[str, Any] = field(default_factory=dict)


@runtime_checkable
class TaskHandler(Protocol):
    """Интерфейс, который нужно реализовать для новой задачи."""

    kind: str
    title: str
    description: str
    payload_model: type[BaseModel]

    def plan(self, params: BaseModel, *, chunk_points: int) -> tuple[PartSpec, ...]: ...

    def run_part(self, part: PartSpec) -> PartOutcome: ...

    def combine(self, parts: Sequence[PartOutcome]) -> dict[str, Any]: ...


# ---------------------------------------------------------------------- реестр
_REGISTRY: dict[str, TaskHandler] = {}


@overload
def register[HandlerT: TaskHandler](handler: type[HandlerT]) -> type[HandlerT]: ...


@overload
def register[HandlerT: TaskHandler](handler: HandlerT) -> HandlerT: ...


def register[HandlerT: TaskHandler](handler: type[HandlerT] | HandlerT) -> type[HandlerT] | HandlerT:
    """Регистрирует обработчик по ``kind`` (декоратор класса или экземпляра).

    Класс инстанцируется сразу: в реестре лежат готовые объекты, а методы
    вызываются как ``handler.plan(...)`` без привязки к классу.
    """
    instance: TaskHandler = handler() if isinstance(handler, type) else handler
    kind = getattr(instance, "kind", None)
    if not kind:
        raise ValueError("Обработчик должен иметь поле kind")
    if kind in _REGISTRY:
        raise ValueError(f"Обработчик {kind} уже зарегистрирован")
    _REGISTRY[kind] = instance
    return handler


def get_handler(kind: str) -> TaskHandler:
    try:
        return _REGISTRY[kind]
    except KeyError as exc:
        raise KeyError(f"Неизвестный вид задачи: {kind}. Доступны: {sorted(_REGISTRY)}") from exc


def all_handlers() -> list[TaskHandler]:
    return [_REGISTRY[kind] for kind in sorted(_REGISTRY)]


def describe_handler(handler: TaskHandler) -> dict[str, Any]:
    """Описание обработчика для API и для генерации формы на frontend."""
    return {
        "kind": handler.kind,
        "title": handler.title,
        "description": handler.description,
        "schema": handler.payload_model.model_json_schema(),
    }


# ------------------------------------------------------------- вспомогательное
def split_range(start: int, end: int, chunk: int) -> tuple[tuple[int, int], ...]:
    """Чистое разбиение диапазона [start, end] на куски размера не больше chunk."""
    if end < start:
        raise ValueError("end >= start")
    size = max(1, chunk)
    pieces: list[tuple[int, int]] = []
    cursor = start
    while cursor <= end:
        stop = min(cursor + size - 1, end)
        pieces.append((cursor, stop))
        cursor = stop + 1
    return tuple(pieces)


def clamp_int(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))
