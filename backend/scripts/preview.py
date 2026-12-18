"""Local Next preview only. Compose runs each process in a separate service."""

import asyncio, os
import uvicorn
from core import cfg
from migrate import migrate
from worker import work


async def main():
    await migrate()
    parent = os.getppid()
    api = uvicorn.Server(
        uvicorn.Config("api:app", host="127.0.0.1", port=18741, access_log=False)
    )

    async def monitor():
        while parent == os.getppid():
            await asyncio.sleep(2)
        api.should_exit = True

    tasks = [
        asyncio.create_task(work(f"worker-{i + 1:02}")) for i in range(cfg.workers)
    ]
    tasks.append(asyncio.create_task(monitor()))
    try:
        await api.serve()
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(main())
