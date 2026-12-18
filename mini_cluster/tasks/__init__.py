from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Any, Protocol, TypedDict, cast

KEY_RE = re.compile(r'^[a-z][a-z0-9_]{0,47}@[1-9][0-9]{0,8}$')


class PartInput(TypedDict):
    ordinal: int
    payload: dict[str, Any]


class PartResult(TypedDict):
    ordinal: int
    payload: dict[str, Any]
    result: dict[str, Any]


class Task(Protocol):
    key: str

    def validate(self, raw: object) -> dict[str, Any]: ...

    def split(self, params: dict[str, Any]) -> Iterable[dict[str, Any]]: ...

    def compute(self, params: dict[str, Any], part: PartInput) -> dict[str, Any]: ...

    def finalize(self, params: dict[str, Any], parts: Sequence[PartResult]) -> dict[str, Any]: ...


TASKS: dict[str, Task] = {}


def register[T](cls: type[T]) -> type[T]:
    key = getattr(cls, 'key', None)
    if not isinstance(key, str) or KEY_RE.fullmatch(key) is None:
        raise ValueError(f'invalid task key: {key!r}')
    for method in ('validate', 'split', 'compute', 'finalize'):
        if not callable(getattr(cls, method, None)):
            raise ValueError(f'task {key}: missing method {method}')
    if key in TASKS:
        raise ValueError(f'duplicate task key: {key}')
    TASKS[key] = cast(Task, cls())
    return cls


def get_task(key: str) -> Task:
    task = TASKS.get(key)
    if task is None:
        raise ValueError(f'unknown task: {key}')
    return task


from mini_cluster.tasks import monte_carlo as _monte_carlo  # noqa: E402, F401
