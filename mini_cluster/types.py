"""Доменные типы строк и результатов запросов."""

from typing import Any, Literal, TypedDict

type JobState = Literal['queued', 'running', 'done', 'failed', 'cancelled']
type TerminalJobState = Literal['done', 'failed', 'cancelled']
type PartState = Literal['queued', 'running', 'done', 'failed', 'cancelled', 'blocked']
type PartKind = Literal['part', 'finalize']
type AttemptOutcome = Literal['active', 'done', 'expired', 'cancelled', 'failed']


class IdRow(TypedDict):
    id: int


class JobStateRow(TypedDict):
    state: JobState


class CapacityRow(TypedDict):
    capacity: int
    tasks: list[str]


class UsedSlotsRow(TypedDict):
    used: int


class ClaimedJob(TypedDict):
    id: int
    slots: int
    task: str
    params: dict[str, Any]


class PartKindRow(TypedDict):
    kind: PartKind


class UnfinishedRow(TypedDict):
    unfinished: bool


class PartRow(TypedDict):
    id: int
    job: int
    ordinal: int
    kind: PartKind
    payload: dict[str, Any]
    state: PartState
    result: dict[str, Any] | None


class PartRef(TypedDict):
    """Минимальные поля части, нужные для завершения попытки."""

    job: int
    id: int
    attempt: int


class PartTask(PartRef):
    """Шаг, выданный воркеру вместе с номером попытки, задачей и резервом слотов."""

    ordinal: int
    kind: PartKind
    payload: dict[str, Any]
    slots: int
    task: str
    params: dict[str, Any]
