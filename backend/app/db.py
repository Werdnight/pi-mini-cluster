"""Пул соединений asyncpg и вспомогательные транзакционные операции."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

import asyncpg

from app.settings import Settings

Json = dict[str, Any] | list[Any] | str | int | float | bool | None


async def _setup_codecs(conn: asyncpg.Connection) -> None:
    """Регистрирует кодеки json/jsonb и numeric.

    json/jsonb — иначе asyncpg не примет dict. numeric — чтобы агрегаты
    (EXTRACT, round, percentile_cont) приходили в API как float, а не Decimal.
    """
    for type_name in ("json", "jsonb"):
        await conn.set_type_codec(
            type_name,
            encoder=json.dumps,
            decoder=json.loads,
            schema="pg_catalog",
        )
    await conn.set_type_codec(
        "numeric",
        encoder=lambda value: str(value),
        decoder=float,
        schema="pg_catalog",
    )


async def create_pool(settings: Settings) -> asyncpg.Pool:
    return await asyncpg.create_pool(
        dsn=settings.database_url,
        min_size=settings.db_pool_min_size,
        max_size=settings.db_pool_max_size,
        command_timeout=settings.db_command_timeout_s,
        init=_setup_codecs,
        server_settings={"application_name": "mini-cluster"},
    )


@asynccontextmanager
async def transaction(pool: asyncpg.Pool) -> AsyncIterator[asyncpg.Connection]:
    """Короткая транзакция: берём соединение, коммитим/откатываем, отпускаем.

    Границы транзакций в системе намеренно узкие: блокировка строки очереди
    удерживается только на время SELECT/UPDATE захвата, вычисление идёт
    уже вне транзакции.
    """
    async with pool.acquire() as conn:
        async with conn.transaction():
            yield conn


async def fetch_one(pool: asyncpg.Pool, query: str, *args: Any) -> dict[str, Any] | None:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(query, *args)
    return dict(row) if row is not None else None


async def fetch_all(pool: asyncpg.Pool, query: str, *args: Any) -> list[dict[str, Any]]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(query, *args)
    return [dict(row) for row in rows]


async def execute(pool: asyncpg.Pool, query: str, *args: Any) -> str:
    async with pool.acquire() as conn:
        return await conn.execute(query, *args)


async def fetch_value(pool: asyncpg.Pool, query: str, *args: Any) -> Any:
    async with pool.acquire() as conn:
        return await conn.fetchval(query, *args)


def rows_to_dicts(rows: Sequence[asyncpg.Record]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]
