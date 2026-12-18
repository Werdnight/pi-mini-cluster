"""PostgreSQL repository for ClusterFlow."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import asyncpg

from core import cfg

SQL_DIR = Path(__file__).with_name("sql")
MIGRATIONS = SQL_DIR / "migrations"
CLAIM = (SQL_DIR / "claim.sql").read_text()

JOB = "select j.*,(select count(output) from pieces where job=j.id) completed from jobs j "


async def codecs(connection: asyncpg.Connection) -> None:
    await connection.set_type_codec(
        "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
    )


def pool() -> asyncpg.Pool:
    return asyncpg.create_pool(cfg.database_url, init=codecs, min_size=1, max_size=8)


class Repository:
    """Encapsulates all SQL and transaction boundaries for the task cluster."""

    def __init__(self, pool: asyncpg.Pool, connection: asyncpg.Connection | None = None):
        self._pool = pool
        self._conn = connection

    @asynccontextmanager
    async def transaction(
        self,
        *,
        isolation: str | None = None,
        readonly: bool = False,
    ) -> AsyncIterator["Repository"]:
        if self._conn is not None:
            async with self._conn.transaction(isolation=isolation, readonly=readonly):
                yield self
            return
        async with self._pool.acquire() as connection:
            async with connection.transaction(isolation=isolation, readonly=readonly):
                yield Repository(self._pool, connection)

    @asynccontextmanager
    async def _db(self) -> AsyncIterator[asyncpg.Connection]:
        if self._conn is not None:
            yield self._conn
            return
        async with self._pool.acquire() as connection:
            yield connection

    async def _fetchval(self, query: str, *args: Any) -> Any:
        async with self._db() as connection:
            return await connection.fetchval(query, *args)

    async def _fetchrow(self, query: str, *args: Any) -> asyncpg.Record | None:
        async with self._db() as connection:
            return await connection.fetchrow(query, *args)

    async def _fetch(self, query: str, *args: Any) -> list[asyncpg.Record]:
        async with self._db() as connection:
            return await connection.fetch(query, *args)

    async def _execute(self, query: str, *args: Any) -> str:
        async with self._db() as connection:
            return await connection.execute(query, *args)

    async def _executemany(self, query: str, args: list[tuple[Any, ...]]) -> None:
        async with self._db() as connection:
            await connection.executemany(query, args)

    async def apply_migrations(self) -> list[str]:
        applied: list[str] = []
        async with self.transaction() as tx:
            await tx._execute("select pg_advisory_xact_lock(941234)")
            await tx._execute("create table if not exists versions(name text primary key)")
            for path in sorted(MIGRATIONS.glob("*.sql")):
                exists = await tx._fetchval(
                    "select exists(select from versions where name=$1)", path.name
                )
                if not exists:
                    await tx._execute(path.read_text())
                    await tx._execute("insert into versions values ($1)", path.name)
                    applied.append(path.name)
        return applied

    async def ready(self) -> int:
        return await self._fetchval("select count(*) from versions")

    async def submit_job(
        self,
        kind: str,
        params: dict[str, Any],
        parts: list[dict[str, Any]],
        priority: int,
        slots: int,
    ) -> int:
        async with self.transaction() as tx:
            job = await tx._fetchval(
                """insert into jobs(kind,params,parts,priority,slots)
                values($1,$2,$3,$4,$5) returning id""",
                kind,
                params,
                len(parts),
                priority,
                slots,
            )
            await tx._executemany(
                "insert into pieces(job,idx,input) values($1,$2,$3)",
                [(job, idx, part) for idx, part in enumerate(parts)],
            )
        return job

    async def list_jobs(
        self,
        state: str,
        q: str,
        limit: int,
        offset: int,
    ) -> tuple[int, list[asyncpg.Record]]:
        condition = "where ($1='' or state=$1) and (id::text like '%'||$2||'%' or kind=$2)"
        async with self.transaction(readonly=True) as tx:
            total = await tx._fetchval("select count(*) from jobs j " + condition, state, q)
            rows = await tx._fetch(
                JOB + condition + " order by id desc limit $3 offset $4",
                state,
                q,
                limit,
                offset,
            )
        return total, rows

    async def job_detail(
        self,
        job_id: int,
    ) -> tuple[asyncpg.Record, list[dict[str, Any]], list[dict[str, Any]]] | None:
        async with self.transaction(isolation="repeatable_read", readonly=True) as tx:
            job = await tx._fetchrow(JOB + "where id=$1", job_id)
            if not job:
                return None
            attempts = await tx._fetch(
                "select * from attempts where job=$1 order by started desc", job_id
            )
            pieces = await tx._fetch(
                "select * from pieces where job=$1 order by idx", job_id
            )
            return job, [dict(r) for r in attempts], [dict(r) for r in pieces]

    async def lock_active_job(self, job_id: int) -> int | None:
        return await self._fetchval(
            "select id from jobs where id=$1 and state in ('queued','running') for update",
            job_id,
        )

    async def stop_job(self, job_id: int, state: str = "cancelled") -> None:
        await self._execute(
            "update jobs set state=$2,ended=clock_timestamp() where id=$1", job_id, state
        )
        await self._execute(
            "update attempts set outcome='cancelled',ended=clock_timestamp() where job=$1 and ended is null",
            job_id,
        )
        await self._execute(
            "update pieces set active=false where job=$1 and active", job_id
        )

    async def summary(
        self,
        minutes: int,
        lease: int,
    ) -> tuple[asyncpg.Record, list[asyncpg.Record], list[asyncpg.Record]]:
        async with self.transaction(isolation="repeatable_read", readonly=True) as tx:
            counts = await tx._fetchrow("""select count(*) total,count(*) filter(where state='done') done,
                count(*) filter(where state='running') running,count(*) filter(where state='queued') queued,
                count(*) filter(where state='failed') failed,count(*) filter(where state='cancelled') cancelled,
                coalesce(avg(extract(epoch from started-created)),0) wait,
                coalesce(avg(extract(epoch from ended-started)),0) duration,
                (select count(*) from attempts where token>1) retries from jobs""")
            workers = await tx._fetch(
                """select w.*,heartbeat>now()-$1*interval '1 second' online,
                coalesce(sum(j.slots) filter(where a.ended is null and a.expires>now()),0) used,
                count(*) filter(where a.outcome='done') completed from workers w
                left join attempts a on a.worker=w.id left join jobs j on j.id=a.job
                group by w.id order by online desc,w.id""",
                lease,
            )
            series = await tx._fetch(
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
        return counts, workers, series

    async def find_claimable_job(self, cpu_slots: int) -> asyncpg.Record | None:
        return await self._fetchrow(CLAIM, cpu_slots)

    async def reserve_piece(self, job_id: int) -> asyncpg.Record:
        return await self._fetchrow(
            """update pieces set active=true,tries=tries+1 where job=$1 and idx=(
            select idx from pieces where job=$1 and output is null and not active order by idx limit 1)
            returning idx,input,tries""",
            job_id,
        )

    async def mark_job_running(self, job_id: int) -> None:
        await self._execute(
            "update jobs set state='running',started=coalesce(started,now()) where id=$1",
            job_id,
        )

    async def create_attempt(
        self,
        job_id: int,
        idx: int,
        token: int,
        worker: str,
        lease: int,
    ) -> None:
        await self._execute(
            """insert into attempts(job,idx,token,worker,expires)
            values($1,$2,$3,$4,now()+$5*interval '1 second')""",
            job_id,
            idx,
            token,
            worker,
            lease,
        )

    async def lock_running_job(self, job_id: int) -> str | None:
        return await self._fetchval(
            "select kind from jobs where id=$1 and state='running' for update", job_id
        )

    async def lock_attempt(self, job_id: int, idx: int, token: int) -> bool | None:
        return await self._fetchval(
            """select expires>clock_timestamp() from attempts
            where job=$1 and idx=$2 and token=$3 and ended is null for update""",
            job_id,
            idx,
            token,
        )

    async def release_piece(
        self,
        job_id: int,
        idx: int,
        token: int,
        output: dict[str, Any] | None,
    ) -> None:
        await self._execute(
            """update pieces set active=false,output=$4 where job=$1 and idx=$2 and tries=$3""",
            job_id,
            idx,
            token,
            output,
        )

    async def has_pending_pieces(self, job_id: int) -> bool:
        return await self._fetchval(
            "select exists(select from pieces where job=$1 and output is null)", job_id
        )

    async def piece_outputs(self, job_id: int) -> list[Any]:
        rows = await self._fetch(
            "select output from pieces where job=$1 order by idx", job_id
        )
        return [row["output"] for row in rows]

    async def clear_piece_output(self, job_id: int, idx: int) -> None:
        await self._execute(
            "update pieces set output=null where job=$1 and idx=$2", job_id, idx
        )

    async def complete_job(self, job_id: int, result: dict[str, Any]) -> None:
        await self._execute(
            "update jobs set result=$2,state='done',ended=clock_timestamp() where id=$1",
            job_id,
            result,
        )

    async def finish_attempt(
        self,
        job_id: int,
        idx: int,
        token: int,
        outcome: str,
        error: str | None,
    ) -> None:
        await self._execute(
            """update attempts set outcome=$4,ended=clock_timestamp(),error=$5
            where job=$1 and idx=$2 and token=$3""",
            job_id,
            idx,
            token,
            outcome,
            error,
        )

    async def expired_attempts(self) -> list[asyncpg.Record]:
        return await self._fetch(
            "select job,idx,token from attempts where ended is null and expires<=now() limit 100"
        )

    async def register_worker(self, worker: str, capacity: int) -> None:
        await self._execute(
            "insert into workers(id,capacity) values($1,$2)", worker, capacity
        )

    async def heartbeat_worker(self, worker: str) -> None:
        await self._execute(
            "update workers set heartbeat=now() where id=$1", worker
        )

    async def extend_leases(self, worker: str, lease: int) -> None:
        await self._execute(
            """update attempts set expires=now()+$2*interval '1 second'
            where worker=$1 and ended is null and expires>clock_timestamp()""",
            worker,
            lease,
        )

    async def has_jobs(self) -> bool:
        return await self._fetchval("select exists(select from jobs)")

    async def expire_all_attempts(self) -> None:
        await self._execute("update attempts set expires=now()-interval '1 second'")

    async def age_job(self, job_id: int, seconds: int) -> None:
        await self._execute(
            "update jobs set created=now()-$2*interval '1 second' where id=$1",
            job_id,
            seconds,
        )

    async def count_active_workers(self) -> int:
        return await self._fetchval(
            "select count(distinct worker) from attempts where ended is null"
        )
