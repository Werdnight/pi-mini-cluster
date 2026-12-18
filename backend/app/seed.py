"""Генерация синтетических данных для исследования планов запросов.

``python -m app.seed --count 100000`` — создаёт не менее 100 000 записей
задач (и частей к ним) для сравнения планов «до/после индекса».
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import uuid

import asyncpg

from app.logging_conf import configure_logging
from app.settings import get_settings

logger = logging.getLogger("cluster.seed")

STATUSES = ["queued", "running", "completed", "completed", "completed", "failed", "canceled"]

TASKS_SQL = """
INSERT INTO tasks (kind, title, payload, status, priority, cpu_slots, attempt_limit,
                   part_count, chunk_points, split_seed, created_at, started_at,
                   finished_at, total_hits, total_points, result, error)
SELECT 'monte_carlo.pi',
       'synthetic-' || g,
       jsonb_build_object('points', 400000, 'seed', g),
       ($2::text[])[1 + (g % array_length($2::text[], 1))],
       (g % 21) - 10,
       1 + (g % 4),
       3,
       1 + (g % 8),
       200000,
       g,
       now() - make_interval(secs => g % 100000),
       now() - make_interval(secs => g % 100000) + interval '2 seconds',
       CASE WHEN g % 7 = 0 THEN NULL
            ELSE now() - make_interval(secs => g % 100000) + interval '7 seconds' END,
       (g * 37) % 400000,
       400000,
       jsonb_build_object('pi_estimate', 3.14159, 'points', 400000),
       CASE WHEN g % 7 = 0 THEN 'synthetic failure' END
  FROM generate_series(1, $1) AS g
"""

PARTS_SQL = """
INSERT INTO task_parts (task_id, idx, seed, points, params, cpu_slots, status, metric, weight, started_at, finished_at)
SELECT t.id,
       s.n,
       (t.split_seed + s.n) % 9223372036854775807,
       200000,
       jsonb_build_object('base_seed', t.split_seed, 'part', s.n),
       t.cpu_slots,
       CASE WHEN t.status = 'queued' THEN 'queued'
            WHEN t.status = 'running' AND s.n = 0 THEN 'running'
            WHEN t.status IN ('canceled', 'failed') AND s.n > 0 THEN 'canceled'
            ELSE 'done' END,
       CASE WHEN t.status = 'completed' THEN (t.total_hits / GREATEST(t.part_count, 1)) ELSE NULL END,
       CASE WHEN t.status = 'completed' THEN 200000 ELSE NULL END,
       t.started_at,
       t.finished_at
  FROM tasks t
  JOIN LATERAL generate_series(0, t.part_count - 1) AS s(n) ON TRUE
 WHERE t.title LIKE 'synthetic-%'
   AND NOT EXISTS (SELECT 1 FROM task_parts p WHERE p.task_id = t.id)
"""


async def generate(dsn: str, count: int) -> None:
    conn = await asyncpg.connect(dsn=dsn)
    try:
        async with conn.transaction():
            await conn.execute(TASKS_SQL, count, STATUSES)
            await conn.execute(PARTS_SQL)
        await conn.execute("ANALYZE tasks; ANALYZE task_parts;")
        total = await conn.fetchval("SELECT count(*) FROM tasks")
        parts = await conn.fetchval("SELECT count(*) FROM task_parts")
        logger.info("seed finished tasks=%d parts=%d requested=%d", total, parts, count)
    finally:
        await conn.close()


async def amain(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Синтетические данные для EXPLAIN (>= 100 000 записей)")
    parser.add_argument("--count", type=int, default=100_000, help="число задач")
    parser.add_argument("--prefix", type=str, default="synthetic-", help="не используется, совместимость")
    args = parser.parse_args(argv)

    settings = get_settings()
    configure_logging(settings, name="cluster.seed")
    if args.count < 100_000:
        logger.warning("count=%d меньше 100000 — для отчёта требуется минимум 100000", args.count)
    await generate(settings.database_url, args.count)


def main() -> None:
    asyncio.run(amain())


if __name__ == "__main__":
    main()
