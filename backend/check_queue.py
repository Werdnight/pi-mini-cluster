"""Integration checks for a newly created, dedicated PostgreSQL database."""

import asyncio
from core import cfg, Pi
from api import app, lifespan, Submit, submit, cancel, detail
from migrate import migrate
from scheduler import claim, finish, recover


async def enqueue(priority):
    return await submit(
        Submit(params={"points": 1000, "seed": 42}, parts=1, slots=2, priority=priority)
    )


async def main():
    assert (
        cfg.database_url.endswith("/orbit_checks")
        and cfg.cpu_slots >= 2
        and cfg.max_tries >= 2
    )
    await migrate()
    async with lifespan(app):
        db = app.state.db
        assert not await db.fetchval("select exists(select from jobs)")
        await db.execute("insert into workers(id,capacity) values('A',2),('B',2)")
        low, high = await enqueue(0), await enqueue(2)
        assert not await claim(db, "A", 1)
        first = await claim(db, "A", 2)
        assert first["id"] == high
        await db.execute("update attempts set expires=now()-interval '1 second'")
        await recover(db)
        other = await claim(db, "B", 2)
        assert other["id"] == high and other["tries"] == 2
        await finish(db, high, 0, 1, {"points": 1, "hits": 0})
        assert (await detail(high)).job.completed == 0
        await finish(db, high, 0, 2, Pi().run(other["input"]))
        print("Priority, slots, expiry and stale result: PASS")
        print((await detail(high)).job)
        await db.execute(
            "update jobs set created=now()-interval '61 seconds' where id=$1", low
        )
        newcomer = await enqueue(2)
        for t in range(1, cfg.max_tries + 1):
            item = await claim(db, "A", 2)
            assert item["id"] == low and item["tries"] == t
            await finish(db, low, 0, t, error="injected test failure")
        d = await detail(low)
        assert d.job.state == "failed" and len(d.attempts) == cfg.max_tries
        await cancel(newcomer)
        assert not await claim(db, "A", 2)
        print("Ageing, attempt limit and queued cancellation: PASS")


if __name__ == "__main__":
    asyncio.run(main())
