from typing import Annotated
from contextlib import asynccontextmanager
from datetime import datetime
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field, ValidationError, ConfigDict
from core import cfg, pool, TASKS, log, Data
from scheduler import stop


@asynccontextmanager
async def lifespan(app):
    async with pool() as db:
        app.state.db = db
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
    return await app.state.db.fetchval("select count(*) from versions")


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
    async with app.state.db.acquire() as c, c.transaction():
        j = await c.fetchval(
            """insert into jobs(kind,params,parts,priority,slots)
            values($1,$2,$3,$4,$5) returning id""",
            data.kind,
            data.params,
            data.parts,
            data.priority,
            data.slots,
        )
        await c.executemany(
            "insert into pieces(job,idx,input) values($1,$2,$3)",
            [(j, i, x) for i, x in enumerate(parts)],
        )
    log.info("job=%s submitted", j)
    return j


JOB = "select j.*,(select count(output) from pieces where job=j.id) completed from jobs j "


@app.get("/api/jobs", operation_id="jobs")
async def jobs(
    state: str = "",
    q: str = "",
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
) -> Page:
    cond = "where ($1='' or state=$1) and (id::text like '%'||$2||'%' or kind=$2)"
    async with app.state.db.acquire() as c:
        count = await c.fetchval("select count(*) from jobs j " + cond, state, q)
        rows = await c.fetch(
            JOB + cond + " order by id desc limit $3 offset $4", state, q, limit, offset
        )
        return Page(total=count, jobs=[Job(**x) for x in rows])


@app.get("/api/jobs/{j}", operation_id="detail")
async def detail(j: int) -> Detail:
    async with (
        app.state.db.acquire() as c,
        c.transaction(isolation="repeatable_read", readonly=True),
    ):
        job = await c.fetchrow(JOB + "where id=$1", j)
        if not job:
            raise HTTPException(404, "Задача не найдена")
        return Detail(
            job=Job(**job),
            attempts=[
                dict(r)
                for r in await c.fetch(
                    "select * from attempts where job=$1 order by started desc", j
                )
            ],
            pieces=[
                dict(r)
                for r in await c.fetch(
                    "select * from pieces where job=$1 order by idx", j
                )
            ],
        )


@app.post("/api/jobs/{j}/cancel", operation_id="cancel")
async def cancel(j: int) -> int:
    async with app.state.db.acquire() as c, c.transaction():
        if not await c.fetchval(
            "select id from jobs where id=$1 and state in ('queued','running') for update",
            j,
        ):
            raise HTTPException(409, "Задача не активна")
        await stop(c, j)
    return j


@app.get("/api/summary", operation_id="summary")
async def summary(minutes: Annotated[int, Query(ge=1, le=10080)] = 60) -> Summary:
    async with (
        app.state.db.acquire() as c,
        c.transaction(isolation="repeatable_read", readonly=True),
    ):
        counts = await c.fetchrow("""select count(*) total,count(*) filter(where state='done') done,
            count(*) filter(where state='running') running,count(*) filter(where state='queued') queued,
            count(*) filter(where state='failed') failed,count(*) filter(where state='cancelled') cancelled,
            coalesce(avg(extract(epoch from started-created)),0) wait,
            coalesce(avg(extract(epoch from ended-started)),0) duration,
            (select count(*) from attempts where token>1) retries from jobs""")
        workers = await c.fetch(
            """select w.*,heartbeat>now()-$1*interval '1 second' online,
            coalesce(sum(j.slots) filter(where a.ended is null and a.expires>now()),0) used,
            count(*) filter(where a.outcome='done') completed from workers w
            left join attempts a on a.worker=w.id left join jobs j on j.id=a.job
            group by w.id order by online desc,w.id""",
            cfg.lease,
        )
        series = await c.fetch(
            """with bins as (select now()-i*step t,step from generate_series(0,24) i,
                (select $1*interval '1 minute'/24 step) s)
            select t as time,count(*) filter(where created>t-step) submitted,
            count(*) filter(where state='done' and ended>t-step and ended<=t) finished,
            count(*) filter(where started<=t and (ended is null or ended>t)) running,
            count(id) filter(where (started is null or started>t) and (ended is null or ended>t)) queued
            from bins left join jobs on created<=t and (ended>t-step or ended is null)
            group by t order by t""",
            minutes,
        )
        return Summary(
            **counts,
            workers=[Worker(**r) for r in workers],
            series=[Sample(**r) for r in series],
            capacity=cfg.cpu_slots,
        )
