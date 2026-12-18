"""Простейший раннер миграций: файлы *.sql в ./migrations, порядок по имени.

Каждый файл применяется в отдельной транзакции; применённые имена хранятся
в таблице ``schema_migrations``. Запуск: ``python -m app.cli.migrate``.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import asyncpg

logger = logging.getLogger("cluster.migrate")

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent.parent / "migrations"

BOOTSTRAP = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    name        TEXT PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    duration_ms INTEGER NOT NULL DEFAULT 0
);
"""


def migration_files(directory: Path = MIGRATIONS_DIR) -> list[Path]:
    return sorted(path for path in directory.glob("*.sql"))


async def apply_migrations(dsn: str, directory: Path = MIGRATIONS_DIR) -> list[str]:
    conn = await asyncpg.connect(dsn=dsn)
    applied: list[str] = []
    try:
        await conn.execute(BOOTSTRAP)
        done = {row["name"] for row in await conn.fetch("SELECT name FROM schema_migrations")}
        for path in migration_files(directory):
            if path.name in done:
                continue
            sql = path.read_text(encoding="utf-8")
            started = asyncio.get_running_loop().time()
            async with conn.transaction():
                await conn.execute(sql)
            duration_ms = int((asyncio.get_running_loop().time() - started) * 1000)
            await conn.execute(
                "INSERT INTO schema_migrations (name, duration_ms) VALUES ($1, $2)",
                path.name,
                duration_ms,
            )
            applied.append(path.name)
            logger.info("migration applied name=%s duration_ms=%d", path.name, duration_ms)
    finally:
        await conn.close()
    return applied


async def main() -> None:
    from app.core.logging import configure_logging
    from app.core.settings import get_settings

    settings = get_settings()
    configure_logging(settings, name="cluster.migrate")
    applied = await apply_migrations(settings.database_url)
    if applied:
        logger.info("migrations applied count=%d names=%s", len(applied), ", ".join(applied))
    else:
        logger.info("migrations up-to-date")


if __name__ == "__main__":
    asyncio.run(main())
