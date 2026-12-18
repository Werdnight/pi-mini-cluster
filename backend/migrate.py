import asyncio

from core import log
from repository import Repository, pool


async def migrate():
    async with pool() as db:
        for name in await Repository(db).apply_migrations():
            log.info("Applied %s", name)


if __name__ == "__main__":
    asyncio.run(migrate())
