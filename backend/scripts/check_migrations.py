"""Check migrations and schema constraints against a real PostgreSQL database."""

import asyncio

import asyncpg

from repository import MIGRATIONS, Repository, pool

PARAMS = {"points": 10, "seed": 42}
PARTS = [{"points": 5, "seed": [42, 0]}, {"points": 5, "seed": [42, 1]}]


async def expect_check_violation(action) -> None:
    try:
        await action
    except asyncpg.CheckViolationError:
        return
    raise AssertionError("expected a CHECK violation")


async def main() -> None:
    files = sorted(path.name for path in MIGRATIONS.glob("*.sql"))
    async with pool() as db:
        repo = Repository(db)
        applied = await repo.apply_migrations()
        assert set(applied) <= set(files), f"unknown migrations applied: {applied}"
        assert await repo.migration_names() == files, "migrations table does not match files"
        again = await repo.apply_migrations()
        assert not again, f"repeat apply returned {again}"
        assert await repo.ready() == len(files)

        job = await repo.submit_job("pi", PARAMS, PARTS, 1, 1)
        detail = await repo.job_detail(job)
        assert detail is not None, "submitted job is missing"
        assert detail[0]["state"] == "queued" and len(detail[2]) == 2

        await expect_check_violation(repo.submit_job("pi", PARAMS, PARTS, 1, 0))
        await expect_check_violation(repo.submit_job("pi", PARAMS, PARTS, 3, 1))
        await expect_check_violation(repo.submit_job("pi", {"points": 1, "seed": 42}, PARTS, 1, 1))
        await expect_check_violation(repo.submit_job("pi", {"seed": 42}, PARTS, 1, 1))

    print("PASS: migrations apply once, constraints hold, repository round-trip works")


if __name__ == "__main__":
    asyncio.run(main())
