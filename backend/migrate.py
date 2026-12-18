import asyncio
from pathlib import Path
from core import pool, log


async def migrate():
    async with pool() as db, db.acquire() as c, c.transaction():
        await c.execute("select pg_advisory_xact_lock(941234)")
        await c.execute("create table if not exists versions(name text primary key)")
        for f in sorted((Path(__file__).with_name("sql") / "migrations").glob("*.sql")):
            if not await c.fetchval(
                "select exists(select from versions where name=$1)", f.name
            ):
                await c.execute(f.read_text())
                await c.execute("insert into versions values ($1)", f.name)
                log.info("Applied %s", f.name)


if __name__ == "__main__":
    asyncio.run(migrate())
