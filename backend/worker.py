import asyncio, socket, uuid, multiprocessing, time, os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from core import cfg, TASKS
from scheduler import claim, finish, recover
from repository import Repository, pool


def calculate(kind, part):
    return TASKS[kind].run(part)


async def process(repo: Repository, executor, item):
    error = output = None
    try:
        output = await asyncio.get_running_loop().run_in_executor(
            executor, calculate, item["kind"], item["input"]
        )
    except Exception as exc:
        error = repr(exc)[:500]
    await finish(repo, item["id"], item["idx"], item["tries"], output, error)


async def work(name=None):
    wid = (name or socket.gethostname()) + "-" + uuid.uuid4().hex[:6]
    running = {}
    async with pool() as db:
        repo = Repository(db)
        await repo.register_worker(wid, cfg.cpu_slots)
        beat = 0
        with ProcessPoolExecutor(
            cfg.cpu_slots, mp_context=multiprocessing.get_context("spawn")
        ) as executor:
            while True:
                if time.monotonic() >= beat:
                    await repo.heartbeat_worker(wid)
                    await repo.extend_leases(wid, cfg.lease)
                    Path("/tmp/beat-" + str(os.getpid())).touch()
                    await recover(repo)
                    beat = time.monotonic() + cfg.lease / 4
                for task in list(running):
                    if task.done():
                        task.result()
                        del running[task]
                free = cfg.cpu_slots - sum(running.values())
                item = await claim(repo, wid, free) if free else None
                if item:
                    running[asyncio.create_task(process(repo, executor, item))] = item[
                        "slots"
                    ]
                    await asyncio.sleep(0)
                else:
                    await asyncio.sleep(min(cfg.poll, cfg.lease / 4))


if __name__ == "__main__":
    asyncio.run(work())
