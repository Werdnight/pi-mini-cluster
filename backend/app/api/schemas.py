"""Pydantic response models for the public JSON API."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class TaskPartResponse(BaseModel):
    id: UUID
    idx: int
    seed: int | None
    points: int
    metric: int | None
    weight: int | None
    status: str
    worker_id: str | None
    attempt_id: UUID | None
    retries: int
    cpu_slots: int
    error: str | None
    started_at: datetime | None
    finished_at: datetime | None
    detail: dict[str, Any] | None = None


class TaskAttemptResponse(BaseModel):
    id: UUID
    part_id: UUID
    worker_id: str | None
    attempt_no: int
    state: str
    error: str | None
    started_at: datetime
    finished_at: datetime | None
    duration_ms: int | None
    part_idx: int | None


class TaskResultRow(BaseModel):
    task_id: UUID
    attempt_id: UUID | None
    metric: int | None
    weight: int | None
    value: float | None


class TaskSummary(BaseModel):
    id: UUID
    kind: str
    title: str
    status: str
    priority: int
    cpu_slots: int
    part_count: int
    chunk_points: int | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error: str | None
    batch_id: UUID | None
    parts_done: int
    parts_running: int
    parts_total: int
    attempts: int


class CreatedTask(BaseModel):
    id: UUID
    kind: str
    title: str
    payload: dict[str, Any]
    status: str
    priority: int
    cpu_slots: int
    attempt_limit: int
    part_count: int
    chunk_points: int | None
    split_seed: int | None
    batch_id: UUID | None
    total_hits: int | None
    total_points: int | None
    result: dict[str, Any] | None
    error: str | None
    cancel_requested_at: datetime | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    updated_at: datetime
    parts: int


class TaskDetail(BaseModel):
    id: UUID
    kind: str
    title: str
    payload: dict[str, Any]
    status: str
    priority: int
    cpu_slots: int
    attempt_limit: int
    part_count: int
    chunk_points: int | None
    split_seed: int | None
    batch_id: UUID | None
    total_hits: int | None
    total_points: int | None
    result: dict[str, Any] | None
    error: str | None
    cancel_requested_at: datetime | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    updated_at: datetime
    parts: list[TaskPartResponse] = Field(default_factory=list)
    attempts: list[TaskAttemptResponse] = Field(default_factory=list, alias="attempts_detail")
    result_row: TaskResultRow | None


class TaskDetailResponse(BaseModel):
    task: TaskDetail


class CreateTaskResponse(BaseModel):
    task: CreatedTask


class TaskListResponse(BaseModel):
    items: list[TaskSummary]
    count: int


class CancelTaskResponse(BaseModel):
    id: UUID
    status: str
    changed: bool
    canceled_parts: int | None = Field(default=None, exclude_if=lambda value: value is None)


class PriorityResponse(BaseModel):
    id: UUID
    priority: int
    status: str


class BenchmarkTaskReference(BaseModel):
    id: str
    parts: int


class BenchmarkCreateResponse(BaseModel):
    batch_id: UUID
    tasks: list[BenchmarkTaskReference]
    label: str


class BenchmarkSummary(BaseModel):
    batch_id: UUID
    tasks: int
    label: str | None
    created_at: datetime | None
    finished_at: datetime | None
    avg_wait_s: float | None
    avg_duration_s: float | None
    wall_seconds: float | None
    tasks_per_second: float | None
    parts_total: int


class BenchmarkListResponse(BaseModel):
    items: list[BenchmarkSummary]


class StatusCount(BaseModel):
    status: str
    tasks: int
    parts: int


class StatusCountsResponse(BaseModel):
    items: list[StatusCount]


class PerformanceResponse(BaseModel):
    total: int
    completed: int
    failed: int
    canceled: int
    avg_duration_s: float | None
    p50_duration_s: float | None
    avg_wait_s: float | None
    error_percent: float | None


class WorkerStats(BaseModel):
    id: str
    host: str | None = None
    status: str
    cpu_slots: int
    concurrency: int | None = None
    last_heartbeat: datetime | None = None
    heartbeat_age_s: float | None = None
    used_slots: int
    parts_done: int
    parts_failed: int
    tasks_done: int


class WorkerStatsResponse(BaseModel):
    items: list[WorkerStats]


class SQLReport(BaseModel):
    key: str
    title: str
    sql: str
    rows: list[dict[str, Any]]
    row_count: int
    error: str | None = None


class SQLReportsResponse(BaseModel):
    reports: list[SQLReport]


class ExplainResponse(BaseModel):
    sql: str
    note: str
    plans: dict[str, list[str]]


class QueueMetrics(BaseModel):
    queued_tasks: int
    active_tasks: int
    queued_parts: int
    running_parts: int
    used_slots: int
    cluster_slots: int
    total_retries: int
    total_attempts: int
    broken_attempts: int


class TimingMetrics(BaseModel):
    avg_wait_s: float | None
    p50_wait_s: float | None
    avg_duration_s: float | None
    max_duration_s: float | None


class MetricsResponse(BaseModel):
    generated_at: datetime
    queue: QueueMetrics
    performance: PerformanceResponse
    timing: TimingMetrics
    workers: list[WorkerStats]


class HealthResponse(BaseModel):
    status: str
    version: str
    database: str
    migrations: int
    handlers: list[str]


class HandlerDescription(BaseModel):
    kind: str
    title: str
    description: str
    schema_: dict[str, Any] = Field(alias="schema")
