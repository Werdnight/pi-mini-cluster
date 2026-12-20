"""Маршруты API: задачи, отмена, приоритеты, бенчмарки, статистика, метрики."""

from __future__ import annotations

import logging
import uuid
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.api.metrics import metrics_payload, prometheus_text
from app.api.schemas import (
    BenchmarkCreateResponse,
    BenchmarkListResponse,
    CancelTaskResponse,
    CreateTaskResponse,
    ExplainResponse,
    MetricsResponse,
    PerformanceResponse,
    PriorityResponse,
    SQLReportsResponse,
    StatusCountsResponse,
    TaskDetailResponse,
    TaskListResponse,
    WorkerStatsResponse,
)
from app.core.settings import get_settings
from app.db import repository as repo
from app.tasks.handlers import get_handler

logger = logging.getLogger("cluster.api.routes")

router = APIRouter(prefix="/api")


# --------------------------------------------------------------- модели ввода
class CreateTaskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(default="monte_carlo.pi", description="Вид задачи (см. GET /api/handlers)")
    payload: dict[str, Any] = Field(default_factory=dict, description="Параметры задачи")
    title: str = Field(default="", max_length=200)
    priority: int = Field(default=0, ge=-10, le=10, description="Приоритет: больше — раньше")
    cpu_slots: int = Field(default=1, ge=1, le=64, description="Запрос CPU-слотов")
    chunk_points: int | None = Field(default=None, ge=1_000, le=50_000_000, description="Размер части")
    attempt_limit: int | None = Field(default=None, ge=1, le=20)


class PriorityIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    priority: int = Field(ge=-10, le=10)


class BenchmarkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = "monte_carlo.pi"
    tasks: int = Field(default=8, ge=1, le=200)
    payload: dict[str, Any] = Field(default_factory=lambda: {"points": 400_000, "seed": 1000})
    priority: int = Field(default=0, ge=-10, le=10)
    cpu_slots: int = Field(default=1, ge=1, le=64)
    chunk_points: int | None = Field(default=None, ge=1_000, le=50_000_000)
    label: str = Field(default="", max_length=80)


def _bad_request(exc: Exception) -> HTTPException:
    if isinstance(exc, ValidationError):
        detail = "; ".join(f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}" for error in exc.errors())
    else:
        detail = str(exc)
    return HTTPException(status_code=422, detail=detail)


def _uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"некорректный идентификатор: {value}") from exc


# ---------------------------------------------------------------------- задачи
@router.post("/tasks", status_code=201, tags=["tasks"], response_model=CreateTaskResponse)
async def create_task(body: CreateTaskIn, request: Request) -> CreateTaskResponse:
    pool = request.app.state.pool
    settings = get_settings()
    try:
        get_handler(body.kind)
        task = await repo.create_task(
            pool,
            settings,
            kind=body.kind,
            payload=body.payload,
            title=body.title,
            priority=body.priority,
            cpu_slots=body.cpu_slots,
            chunk_points=body.chunk_points,
            attempt_limit=body.attempt_limit,
        )
    except KeyError as exc:
        raise HTTPException(status_code=422, detail=str(exc.args[0] if exc.args else exc)) from exc
    except (ValidationError, ValueError) as exc:
        raise _bad_request(exc) from exc
    logger.info(
        "task created kind=%s parts=%d priority=%d slots=%d", body.kind, task["parts"], body.priority, body.cpu_slots
    )
    return CreateTaskResponse.model_validate({"task": task})


@router.get("/tasks", tags=["tasks"], response_model=TaskListResponse)
async def list_tasks(
    request: Request,
    status: Literal["queued", "running", "cancelling", "completed", "failed", "canceled"] | None = None,
    kind: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> TaskListResponse:
    items = await repo.list_tasks(request.app.state.pool, status=status, kind=kind, limit=limit, offset=offset)
    return TaskListResponse.model_validate({"items": items, "count": len(items)})


@router.get("/tasks/{task_id}", tags=["tasks"], response_model=TaskDetailResponse)
async def get_task(task_id: str, request: Request) -> TaskDetailResponse:
    task = await repo.get_task(request.app.state.pool, _uuid(task_id))
    if task is None:
        raise HTTPException(status_code=404, detail="задача не найдена")
    return TaskDetailResponse.model_validate({"task": task})


@router.post("/tasks/{task_id}/cancel", tags=["tasks"], response_model=CancelTaskResponse)
async def cancel_task(task_id: str, request: Request) -> CancelTaskResponse:
    pool = request.app.state.pool
    task = await repo.get_task(pool, _uuid(task_id))
    if task is None:
        raise HTTPException(status_code=404, detail="задача не найдена")
    try:
        handler = get_handler(task["kind"])
    except KeyError as exc:
        raise HTTPException(status_code=409, detail=f"неизвестный вид задачи: {task['kind']}") from exc
    outcome = await repo.cancel_task(pool, handler, task["id"])
    if outcome is None:
        raise HTTPException(status_code=404, detail="задача не найдена")
    logger.info("task cancel requested id=%s changed=%s", task_id, outcome.get("changed"))
    return CancelTaskResponse.model_validate(outcome)


@router.post("/tasks/{task_id}/priority", tags=["tasks"], response_model=PriorityResponse)
async def change_priority(task_id: str, body: PriorityIn, request: Request) -> PriorityResponse:
    row = await repo.set_priority(request.app.state.pool, _uuid(task_id), body.priority)
    if row is None:
        raise HTTPException(status_code=404, detail="задача не найдена или уже завершена")
    return PriorityResponse.model_validate(row)


# ------------------------------------------------------------------ бенчмарки
@router.post("/benchmarks", status_code=201, tags=["benchmarks"], response_model=BenchmarkCreateResponse)
async def create_benchmark(body: BenchmarkIn, request: Request) -> BenchmarkCreateResponse:
    """Серия однотипных задач для исследования производительности."""
    import uuid as uuid_mod

    pool = request.app.state.pool
    settings = get_settings()
    batch_id = uuid_mod.uuid4()
    handler = get_handler(body.kind)
    created: list[dict[str, Any]] = []
    for index in range(body.tasks):
        payload = dict(body.payload)
        if "seed" in payload and isinstance(payload["seed"], int):
            payload["seed"] = payload["seed"] + index
        try:
            task = await repo.create_task(
                pool,
                settings,
                kind=body.kind,
                payload=payload,
                title=f"{body.label or 'бенчмарк'} #{index + 1}",
                priority=body.priority,
                cpu_slots=body.cpu_slots,
                chunk_points=body.chunk_points,
                batch_id=batch_id,
            )
        except (ValidationError, ValueError) as exc:
            raise _bad_request(exc) from exc
        created.append({"id": str(task["id"]), "parts": task["parts"]})
    logger.info("benchmark batch created batch=%s tasks=%d kind=%s", batch_id, len(created), handler.kind)
    return BenchmarkCreateResponse.model_validate({"batch_id": batch_id, "tasks": created, "label": body.label})


@router.get("/benchmarks", tags=["benchmarks"], response_model=BenchmarkListResponse)
async def list_benchmarks(request: Request) -> BenchmarkListResponse:
    rows = await repo.fetch_all(
        request.app.state.pool,
        """
        SELECT b.batch_id,
               count(*)::int AS tasks,
               min(b.title) AS label,
               min(b.created_at) AS created_at,
               max(b.finished_at) AS finished_at,
               round(avg(EXTRACT(EPOCH FROM (b.started_at - b.created_at)))::numeric, 3) AS avg_wait_s,
               round(avg(EXTRACT(EPOCH FROM (b.finished_at - b.started_at)))::numeric, 3) AS avg_duration_s,
               round(EXTRACT(EPOCH FROM (max(b.finished_at) - min(b.created_at)))::numeric, 3) AS wall_seconds,
               round(count(*)::numeric / NULLIF(EXTRACT(EPOCH FROM (max(b.finished_at) - min(b.created_at))), 0), 2) AS tasks_per_second,
               (SELECT count(*) FROM tasks t WHERE t.batch_id = b.batch_id)::int AS parts_total
          FROM tasks b
         WHERE b.batch_id IS NOT NULL
         GROUP BY b.batch_id
         ORDER BY min(b.created_at) DESC
         LIMIT 25
        """,
    )
    return BenchmarkListResponse.model_validate({"items": rows})


# ----------------------------------------------------------------- статистика
@router.get("/stats/statuses", tags=["stats"], response_model=StatusCountsResponse)
async def stats_statuses(request: Request) -> StatusCountsResponse:
    return StatusCountsResponse.model_validate({"items": await repo.status_counts(request.app.state.pool)})


@router.get("/stats/performance", tags=["stats"], response_model=PerformanceResponse)
async def stats_performance(request: Request) -> PerformanceResponse:
    return PerformanceResponse.model_validate(await repo.performance(request.app.state.pool))


@router.get("/stats/per-worker", tags=["stats"], response_model=WorkerStatsResponse)
async def stats_per_worker(request: Request) -> WorkerStatsResponse:
    return WorkerStatsResponse.model_validate({"items": await repo.per_worker(request.app.state.pool)})


@router.get("/stats/sql", tags=["stats"], response_model=SQLReportsResponse)
async def stats_sql(request: Request) -> SQLReportsResponse:
    """Набор обязательных SQL-запросов уровня 3 с результатами."""
    return SQLReportsResponse.model_validate({"reports": await repo.run_reports(request.app.state.pool)})


@router.get("/stats/explain", tags=["stats"], response_model=ExplainResponse)
async def stats_explain(request: Request) -> ExplainResponse:
    """План запроса выбора следующей части: до и после индекса."""
    return ExplainResponse.model_validate(await repo.explain_next_part(request.app.state.pool, get_settings()))


# -------------------------------------------------------------------- метрики
@router.get("/metrics", tags=["metrics"], response_model=MetricsResponse)
async def metrics_json(request: Request) -> MetricsResponse:
    return MetricsResponse.model_validate(await metrics_payload(request.app.state.pool))


@router.get("/metrics/prometheus", tags=["metrics"], include_in_schema=False)
async def metrics_prometheus(request: Request) -> Any:
    from fastapi.responses import PlainTextResponse

    return PlainTextResponse(await prometheus_text(request.app.state.pool), media_type="text/plain; version=0.0.4")
