"""Доменные типы строк и результатов запросов."""

from typing import Literal, TypedDict

type JobState = Literal['queued', 'running', 'done', 'failed', 'cancelled']
type TerminalJobState = Literal['done', 'failed', 'cancelled']
type PartState = Literal['queued', 'running', 'done', 'failed', 'cancelled']
type AttemptOutcome = Literal['active', 'done', 'expired', 'cancelled', 'failed']


class JobParams(TypedDict):
    """Проверенные параметры новой задачи."""

    points: int
    seed: int
    chunk: int
    priority: int
    slots: int


class IdRow(TypedDict):
    id: int


class JobStateRow(TypedDict):
    state: JobState


class CapacityRow(TypedDict):
    capacity: int


class UsedSlotsRow(TypedDict):
    used: int


class ClaimedJob(TypedDict):
    id: int
    slots: int


class PartRow(TypedDict):
    id: int
    job: int
    ordinal: int
    points: int
    seed: int
    state: PartState
    hits: int | None


class PartRef(TypedDict):
    """Минимальные поля части, нужные для завершения попытки."""

    job: int
    id: int
    attempt: int


class PartTask(PartRef):
    """Часть, выданная воркеру вместе с номером попытки и резервом слотов."""

    points: int
    seed: int
    slots: int
