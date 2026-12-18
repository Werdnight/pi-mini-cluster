"""Integration tests. Run only on a dedicated database with no external workers."""

import asyncio, sys, os, time, signal, statistics
from pathlib import Path
from api import app, lifespan, submit, Submit, cancel, summary, detail
from scheduler import finish
from migrate import migrate


async def create(n, slots=1, priority=1):
    return await submit(
        Submit(
            params={"points": n, "seed": 42}, parts=24, slots=slots, priority=priority
        )
    )


async def wait(job):
    async with asyncio.timeout(120):
        while True:
            d = await detail(job)
            if d.job.ended:
                assert d.job.state == "done", d.job
                return d
            await asyncio.sleep(0.05)


async def launch(n):
    return [
        await asyncio.create_subprocess_exec(
            sys.executable,
            str(Path(__file__).resolve().parent.parent / "worker.py"),
            start_new_session=True,
        )
        for _ in range(n)
    ]


def kill(p):
    if p.returncode is None:
        os.killpg(p.pid, signal.SIGKILL)


async def main():
    await migrate()
    async with lifespan(app):
        db = app.state.db
        assert not (await summary()).total, "Use an empty test DB"
        ps = await launch(3)
        try:
            j = await create(120000000, 1, 2)
            b = await create(300000000, 1, 0)
            async with asyncio.timeout(30):
                while not await db.fetchval(
                    "select count(distinct worker)=3 from attempts where ended is null"
                ):
                    await asyncio.sleep(0.02)
            kill(ps[0])
            print("KILL", ps[0].pid)
            await cancel(b)
            assert (await detail(b)).job.state == "cancelled"
            d = await wait(j)
            lost = next(a for a in d.attempts if a["outcome"] == "expired")
            await finish(db, j, lost["idx"], lost["token"], {"hits": 0, "points": 1})
            assert (await detail(j)).job.result == d.job.result
            for a in d.attempts:
                print(a["job"], a["idx"], a["token"], a["worker"], a["outcome"])
            print("Result", d.job.result, "retries", (await summary()).retries)
            assert len([a for a in d.attempts if a["outcome"] == "done"]) == 24
        finally:
            for p in ps:
                kill(p)
            for p in ps:
                await p.wait()
        for n in [1, 2, 4]:
            ps = await launch(n)
            try:
                await wait(await create(24000000))
                elapsed = []
                for _ in range(3):
                    start = time.perf_counter()
                    result = await wait(await create(120000000))
                    elapsed.append(round(time.perf_counter() - start, 3))
                    assert result.job.result == d.job.result
                print(
                    "workers",
                    n,
                    "seconds",
                    elapsed,
                    "median",
                    statistics.median(elapsed),
                    flush=True,
                )
            finally:
                for p in ps:
                    kill(p)
                for p in ps:
                    await p.wait()


if __name__ == "__main__":
    asyncio.run(main())
