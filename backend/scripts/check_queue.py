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
        repo = app.state.repo
        assert not await repo.has_jobs()
        await repo.register_worker("A", 2)
        await repo.register_worker("B", 2)
        low, high = await enqueue(0), await enqueue(2)
        assert not await claim(repo, "A", 1)
        first = await claim(repo, "A", 2)
        assert first["id"] == high
        await repo.expire_all_attempts()
        await recover(repo)
        other = await claim(repo, "B", 2)
        assert other["id"] == high and other["tries"] == 2
        await finish(repo, high, 0, 1, {"points": 1, "hits": 0})
        assert (await detail(high)).job.completed == 0
        await finish(repo, high, 0, 2, Pi().run(other["input"]))
        print("Priority, slots, expiry and stale result: PASS")
        print((await detail(high)).job)
        await repo.age_job(low, 61)
        newcomer = await enqueue(2)
        for t in range(1, cfg.max_tries + 1):
            item = await claim(repo, "A", 2)
            assert item["id"] == low and item["tries"] == t
            await finish(repo, low, 0, t, error="injected test failure")
        d = await detail(low)
        assert d.job.state == "failed" and len(d.attempts) == cfg.max_tries
        await cancel(newcomer)
        assert not await claim(repo, "A", 2)
        print("Ageing, attempt limit and queued cancellation: PASS")


if __name__ == "__main__":
    asyncio.run(main())
