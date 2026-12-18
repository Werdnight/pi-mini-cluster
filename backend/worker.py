import asyncio, socket, uuid, multiprocessing, time, os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from core import pool, cfg, TASKS
from scheduler import claim, finish, recover


def calculate(kind, part):
    return TASKS[kind].run(part)


async def process(db, executor, item):
    error = output = None
    try:
        output = await asyncio.get_running_loop().run_in_executor(
            executor, calculate, item["kind"], item["input"]
        )
    except Exception as exc:
        error = repr(exc)[:500]
    await finish(db, item["id"], item["idx"], item["tries"], output, error)


async def work(name=None):
    wid = (name or socket.gethostname()) + "-" + uuid.uuid4().hex[:6]
    running = {}
    async with pool() as db:
        await db.execute(
            "insert into workers(id,capacity) values($1,$2)", wid, cfg.cpu_slots
        )
        beat = 0
        with ProcessPoolExecutor(
            cfg.cpu_slots, mp_context=multiprocessing.get_context("spawn")
        ) as executor:
            while True:
                if time.monotonic() >= beat:
                    await db.execute(
                        "update workers set heartbeat=now() where id=$1", wid
                    )
                    await db.execute(
                        """update attempts set expires=now()+$2*interval '1 second'
                        where worker=$1 and ended is null and expires>clock_timestamp()""",
                        wid,
                        cfg.lease,
                    )
                    Path("/tmp/beat-" + str(os.getpid())).touch()
                    await recover(db)
                    beat = time.monotonic() + cfg.lease / 4
                for task in list(running):
                    if task.done():
                        task.result()
                        del running[task]
                free = cfg.cpu_slots - sum(running.values())
                item = await claim(db, wid, free) if free else None
                if item:
                    running[asyncio.create_task(process(db, executor, item))] = item[
                        "slots"
                    ]
                    await asyncio.sleep(0)
                else:
                    await asyncio.sleep(min(cfg.poll, cfg.lease / 4))


if __name__ == "__main__":
    asyncio.run(work())
