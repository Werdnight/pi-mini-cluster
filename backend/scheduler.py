from pathlib import Path
from core import cfg, log, TASKS

CLAIM = (Path(__file__).with_name("sql") / "claim.sql").read_text()


async def claim(db, worker, free):
    async with db.acquire() as c, c.transaction():
        # Do not let small newcomers indefinitely consume slots needed by the queue head.
        row = await c.fetchrow(CLAIM, cfg.cpu_slots)
        if not row or row["slots"] > free:
            return
        j = row["id"]
        p = await c.fetchrow(
            """update pieces set active=true,tries=tries+1 where job=$1 and idx=(
            select idx from pieces where job=$1 and output is null and not active order by idx limit 1)
            returning idx,input,tries""",
            j,
        )
        await c.execute(
            "update jobs set state='running',started=coalesce(started,now()) where id=$1",
            j,
        )
        await c.execute(
            """insert into attempts(job,idx,token,worker,expires)
            values($1,$2,$3,$4,now()+$5*interval '1 second')""",
            j,
            p["idx"],
            p["tries"],
            worker,
            cfg.lease,
        )
        log.info(
            "job=%s part=%s attempt=%s worker=%s slots=%s",
            j,
            p["idx"],
            p["tries"],
            worker,
            row["slots"],
        )
        return dict(**row, **p)


async def stop(c, j, state="cancelled"):
    # Caller owns the job row lock. Completed pieces remain for diagnostics.
    await c.execute(
        "update jobs set state=$2,ended=clock_timestamp() where id=$1", j, state
    )
    await c.execute(
        "update attempts set outcome='cancelled',ended=clock_timestamp() where job=$1 and ended is null",
        j,
    )
    await c.execute("update pieces set active=false where job=$1 and active", j)
    log.info("job=%s %s", j, state)


async def finish(db, j, i, t, output=None, error=None, reap=False):
    async with db.acquire() as c, c.transaction():
        kind = await c.fetchval(
            "select kind from jobs where id=$1 and state='running' for update", j
        )
        if not kind:
            return
        live = await c.fetchval(
            """select expires>clock_timestamp() from attempts
            where job=$1 and idx=$2 and token=$3 and ended is null for update""",
            j,
            i,
            t,
        )
        if live is None or (live and reap):
            return
        state = "expired" if not live else "failed" if error is not None else "done"
        if state != "done":
            output = None
        await c.execute(
            """update pieces set active=false,output=$4 where job=$1 and idx=$2 and tries=$3""",
            j,
            i,
            t,
            output,
        )
        if state == "done":
            pending = await c.fetchval(
                "select exists(select from pieces where job=$1 and output is null)", j
            )
            if not pending:
                rows = await c.fetch(
                    "select output from pieces where job=$1 order by idx", j
                )
                try:
                    result = TASKS[kind].merge([r[0] for r in rows])
                except Exception as exc:
                    state, error = "failed", str(exc)
                    await c.execute(
                        "update pieces set output=null where job=$1 and idx=$2", j, i
                    )
                else:
                    await c.execute(
                        "update jobs set result=$2,state='done',ended=clock_timestamp() where id=$1",
                        j,
                        result,
                    )
        await c.execute(
            """update attempts set outcome=$4,ended=clock_timestamp(),error=$5
            where job=$1 and idx=$2 and token=$3""",
            j,
            i,
            t,
            state,
            error,
        )
        log.info("job=%s part=%s attempt=%s %s %s", j, i, t, state, error or "")
        if state != "done" and t >= cfg.max_tries:
            await stop(c, j, "failed")


async def recover(db):
    for a in await db.fetch(
        "select job,idx,token from attempts where ended is null and expires<=now() limit 100"
    ):
        await finish(db, *a, reap=True)
