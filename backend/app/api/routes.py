"""Маршруты API: задачи, отмена, приоритеты, бенчмарки, статистика, метрики."""

from __future__ import annotations

import logging
import uuid
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.api.metrics import metrics_payload, prometheus_text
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
@router.post("/tasks", status_code=201, tags=["tasks"])
async def create_task(body: CreateTaskIn, request: Request) -> dict[str, Any]:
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
    return {"task": task}


@router.get("/tasks", tags=["tasks"])
async def list_tasks(
    request: Request,
    status: Literal["queued", "running", "cancelling", "completed", "failed", "canceled"] | None = None,
    kind: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    items = await repo.list_tasks(request.app.state.pool, status=status, kind=kind, limit=limit, offset=offset)
    return {"items": items, "count": len(items)}


@router.get("/tasks/{task_id}", tags=["tasks"])
async def get_task(task_id: str, request: Request) -> dict[str, Any]:
    task = await repo.get_task(request.app.state.pool, _uuid(task_id))
    if task is None:
        raise HTTPException(status_code=404, detail="задача не найдена")
    return {"task": task}


@router.post("/tasks/{task_id}/cancel", tags=["tasks"])
async def cancel_task(task_id: str, request: Request) -> dict[str, Any]:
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
    return outcome


@router.post("/tasks/{task_id}/priority", tags=["tasks"])
async def change_priority(task_id: str, body: PriorityIn, request: Request) -> dict[str, Any]:
    row = await repo.set_priority(request.app.state.pool, _uuid(task_id), body.priority)
    if row is None:
        raise HTTPException(status_code=404, detail="задача не найдена или уже завершена")
    return row


# ------------------------------------------------------------------ бенчмарки
@router.post("/benchmarks", status_code=201, tags=["benchmarks"])
async def create_benchmark(body: BenchmarkIn, request: Request) -> dict[str, Any]:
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
    return {"batch_id": str(batch_id), "tasks": created, "label": body.label}


@router.get("/benchmarks", tags=["benchmarks"])
async def list_benchmarks(request: Request) -> dict[str, Any]:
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
    return {"items": rows}


# ----------------------------------------------------------------- статистика
@router.get("/stats/statuses", tags=["stats"])
async def stats_statuses(request: Request) -> dict[str, Any]:
    return {"items": await repo.status_counts(request.app.state.pool)}


@router.get("/stats/performance", tags=["stats"])
async def stats_performance(request: Request) -> dict[str, Any]:
    return {"performance": await repo.performance(request.app.state.pool)}


@router.get("/stats/per-worker", tags=["stats"])
async def stats_per_worker(request: Request) -> dict[str, Any]:
    return {"items": await repo.per_worker(request.app.state.pool)}


@router.get("/stats/sql", tags=["stats"])
async def stats_sql(request: Request) -> dict[str, Any]:
    """Набор обязательных SQL-запросов уровня 3 с результатами."""
    return {"reports": await repo.run_reports(request.app.state.pool)}


@router.get("/stats/explain", tags=["stats"])
async def stats_explain(request: Request) -> dict[str, Any]:
    """План запроса выбора следующей части: до и после индекса."""
    return await repo.explain_next_part(request.app.state.pool, get_settings())


# -------------------------------------------------------------------- метрики
@router.get("/metrics", tags=["metrics"])
async def metrics_json(request: Request) -> dict[str, Any]:
    return await metrics_payload(request.app.state.pool)


@router.get("/metrics/prometheus", tags=["metrics"], include_in_schema=False)
async def metrics_prometheus(request: Request) -> Any:
    from fastapi.responses import PlainTextResponse

    return PlainTextResponse(await prometheus_text(request.app.state.pool), media_type="text/plain; version=0.0.4")
