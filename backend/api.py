from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core import TASKS, Data, cfg, log
from repository import Repository, pool
from scheduler import stop


@asynccontextmanager
async def lifespan(app):
    async with pool() as db:
        app.state.repo = Repository(db)
        yield


app = FastAPI(title="Orbit", lifespan=lifespan)


class Submit(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    kind: str = "pi"
    params: Data
    parts: int = Field(ge=1, le=1000)
    slots: int = Field(ge=1, le=32)
    priority: int = Field(ge=0, le=2)


class Job(Submit):
    id: int
    state: str
    created: datetime
    started: datetime | None
    ended: datetime | None
    result: Data | None
    completed: int


class Worker(BaseModel):
    id: str
    capacity: int
    used: int
    heartbeat: datetime
    online: bool
    completed: int


class Sample(BaseModel):
    time: datetime
    submitted: int
    finished: int
    running: int
    queued: int


class Summary(BaseModel):
    total: int
    done: int
    running: int
    queued: int
    failed: int
    cancelled: int
    wait: float
    duration: float
    retries: int
    workers: list[Worker]
    series: list[Sample]
    capacity: int


class Page(BaseModel):
    total: int
    jobs: list[Job]


class Detail(BaseModel):
    job: Job
    attempts: list[Data]
    pieces: list[Data]


@app.get("/api/ready", operation_id="ready")
async def ready():
    return await app.state.repo.ready()


@app.post("/api/jobs", operation_id="submit")
async def submit(data: Submit) -> int:
    if data.slots > cfg.cpu_slots:
        raise HTTPException(422, "Превышена ёмкость воркера")
    if data.kind not in TASKS:
        raise HTTPException(422, "Неизвестная задача")
    try:
        parts = TASKS[data.kind].split(data.params, data.parts)
    except (ValidationError, ValueError) as e:
        raise HTTPException(422, str(e)) from e
    if len(parts) != data.parts:
        raise HTTPException(422, "Ошибка разбиения")
    job = await app.state.repo.submit_job(
        data.kind,
        data.params,
        parts,
        data.priority,
        data.slots,
    )
    log.info("job=%s submitted", job)
    return job


@app.get("/api/jobs", operation_id="jobs")
async def jobs(
    state: str = "",
    q: str = "",
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
) -> Page:
    total, rows = await app.state.repo.list_jobs(state, q, limit, offset)
    return Page(total=total, jobs=[Job(**x) for x in rows])


@app.get("/api/jobs/{j}", operation_id="detail")
async def detail(j: int) -> Detail:
    result = await app.state.repo.job_detail(j)
    if result is None:
        raise HTTPException(404, "Задача не найдена")
    job, attempts, pieces = result
    return Detail(job=Job(**job), attempts=attempts, pieces=pieces)


@app.post("/api/jobs/{j}/cancel", operation_id="cancel")
async def cancel(j: int) -> int:
    async with app.state.repo.transaction() as tx:
        if not await tx.lock_active_job(j):
            raise HTTPException(409, "Задача не активна")
        await stop(tx, j)
    return j


@app.get("/api/summary", operation_id="summary")
async def summary(minutes: Annotated[int, Query(ge=1, le=10080)] = 60) -> Summary:
    counts, workers, series = await app.state.repo.summary(minutes, cfg.lease)
    return Summary(
        **counts,
        workers=[Worker(**r) for r in workers],
        series=[Sample(**r) for r in series],
        capacity=cfg.cpu_slots,
    )
