"""SQL-слой кластера: вся работа с базой выполняется только на сервере.

Границы транзакций:
* захват части — одна транзакция (SELECT ... FOR UPDATE SKIP LOCKED + UPDATE
  + INSERT attempt), блокировка строки не удерживается во время вычислений;
* фиксация результата — отдельная короткая транзакция, защита от устаревшей
  попытки через условие ``attempt_id = $me AND status = 'running'``;
* итог задачи — транзакция с блокировкой строки задачи (``FOR UPDATE``),
  поэтому двух итоговых результатов быть не может (PK в ``results``).
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import asyncpg

from app.db import fetch_all, fetch_one, fetch_value, transaction
from app.handlers import get_handler  # импорт гарантирует регистрацию обработчиков
from app.protocol import PartOutcome, PartSpec, TaskHandler
from app.settings import Settings

FINALIZABLE = ("queued", "running", "cancelling")


# ===================================================================== воркеры
async def register_worker(pool: asyncpg.Pool, settings: Settings, *, status: str = "starting") -> dict[str, Any]:
    worker_id = settings.resolved_worker_id
    row = await fetch_one(
        pool,
        """
        INSERT INTO workers (id, host, pid, cpu_slots, concurrency, status, last_heartbeat, started_at)
        VALUES ($1, $2, $3, $4, $5, $6, now(), now())
        ON CONFLICT (id) DO UPDATE SET
            host = EXCLUDED.host,
            pid = EXCLUDED.pid,
            cpu_slots = EXCLUDED.cpu_slots,
            concurrency = EXCLUDED.concurrency,
            status = EXCLUDED.status,
            last_heartbeat = now(),
            stopped_at = NULL
        RETURNING *
        """,
        worker_id,
        socket_hostname(),
        os_getpid(),
        settings.worker_cpu_slots,
        settings.worker_concurrency,
        status,
    )
    return row or {}


async def heartbeat(pool: asyncpg.Pool, worker_id: str, status: str) -> None:
    await fetch_value(pool, "UPDATE workers SET last_heartbeat = now(), status = $2 WHERE id = $1", worker_id, status)


async def unregister_worker(pool: asyncpg.Pool, worker_id: str) -> None:
    await fetch_value(
        pool,
        "UPDATE workers SET status = 'stopped', stopped_at = now(), last_heartbeat = now() WHERE id = $1",
        worker_id,
    )


def socket_hostname() -> str:
    import socket

    return socket.gethostname()


def os_getpid() -> int:
    import os

    return os.getpid()


# ====================================================================== задачи
async def create_task(
    pool: asyncpg.Pool,
    settings: Settings,
    *,
    kind: str,
    payload: dict[str, Any],
    title: str = "",
    priority: int = 0,
    cpu_slots: int = 1,
    chunk_points: int | None = None,
    attempt_limit: int | None = None,
    batch_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Создаёт задачу и её детерминированные части одной транзакцией."""
    handler = get_handler(kind)
    params = handler.payload_model.model_validate(payload)
    chunk = chunk_points or settings.default_chunk_points
    specs: tuple[PartSpec, ...] = handler.plan(params, chunk_points=chunk)
    if not specs:
        raise ValueError("Разбиение не создало ни одной части")

    payload_json = params.model_dump(mode="json")
    split_seed = getattr(params, "seed", None)
    limit = attempt_limit or settings.max_attempts

    async with transaction(pool) as conn:
        task = await conn.fetchrow(
            """
            INSERT INTO tasks (kind, title, payload, priority, cpu_slots, attempt_limit,
                               part_count, chunk_points, split_seed, batch_id)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
            RETURNING *
            """,
            kind,
            title or handler.title,
            payload_json,
            priority,
            cpu_slots,
            limit,
            len(specs),
            chunk,
            split_seed,
            batch_id,
        )
        assert task is not None
        await conn.executemany(
            """
            INSERT INTO task_parts (task_id, idx, seed, points, params, cpu_slots, status)
            VALUES ($1, $2, $3, $4, $5, $6, 'queued')
            """,
            [
                (task["id"], spec.index, spec.seed, spec.weight, dict(spec.params), cpu_slots)
                for spec in specs
            ],
        )
    result = dict(task)
    result["parts"] = len(specs)
    return result


async def get_task(pool: asyncpg.Pool, task_id: uuid.UUID) -> dict[str, Any] | None:
    task = await fetch_one(pool, "SELECT * FROM tasks WHERE id = $1", task_id)
    if task is None:
        return None
    task["parts"] = await fetch_all(
        pool,
        """
        SELECT id, idx, seed, points, metric, weight, status, worker_id, attempt_id,
               retries, cpu_slots, error, started_at, finished_at, detail
          FROM task_parts WHERE task_id = $1 ORDER BY idx
        """,
        task_id,
    )
    task["attempts"] = await fetch_all(
        pool,
        """
        SELECT a.id, a.part_id, a.worker_id, a.attempt_no, a.state, a.error,
               a.started_at, a.finished_at, a.duration_ms, p.idx AS part_idx
          FROM attempts a
          LEFT JOIN task_parts p ON p.id = a.part_id
         WHERE a.task_id = $1
         ORDER BY a.started_at DESC
        """,
        task_id,
    )
    task["result_row"] = await fetch_one(pool, "SELECT * FROM results WHERE task_id = $1", task_id)
    return task


async def list_tasks(
    pool: asyncpg.Pool,
    *,
    status: str | None = None,
    kind: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[dict[str, Any]]:
    rows = await fetch_all(
        pool,
        """
        SELECT t.id, t.kind, t.title, t.status, t.priority, t.cpu_slots, t.part_count,
               t.chunk_points, t.created_at, t.started_at, t.finished_at, t.error,
               t.batch_id,
               (SELECT count(*) FROM task_parts p WHERE p.task_id = t.id AND p.status = 'done') AS parts_done,
               (SELECT count(*) FROM task_parts p WHERE p.task_id = t.id AND p.status = 'running') AS parts_running,
               (SELECT count(*) FROM task_parts p WHERE p.task_id = t.id) AS parts_total,
               (SELECT count(*) FROM attempts a WHERE a.task_id = t.id) AS attempts
          FROM tasks t
         WHERE ($1::text IS NULL OR t.status = $1)
           AND ($2::text IS NULL OR t.kind = $2)
         ORDER BY t.created_at DESC
         LIMIT $3 OFFSET $4
        """,
        status,
        kind,
        limit,
        offset,
    )
    return rows


# ====================================================================== захват
async def claim_part(pool: asyncpg.Pool, settings: Settings, *, capacity: int) -> dict[str, Any] | None:
    """Атомарно выбирает следующую часть и закрепляет её за воркером.

    Одна транзакция: SELECT ... FOR UPDATE SKIP LOCKED (не блокирует очередь
    у остальных воркеров), UPDATE состояния, INSERT истории попытки.
    Проверка ёмкости CPU-слотов выполняется в том же запросе.
    """
    worker_id = settings.resolved_worker_id
    attempt_id = uuid.uuid4()
    aging = settings.priority_aging_seconds

    async with transaction(pool) as conn:
        row = await conn.fetchrow(
            """
            WITH used AS (
                SELECT COALESCE(SUM(p2.cpu_slots), 0)::int AS slots
                  FROM task_parts p2
                 WHERE p2.worker_id = $1 AND p2.status = 'running'
            )
            UPDATE task_parts p
               SET status = 'running',
                   worker_id = $1,
                   attempt_id = $2,
                   started_at = now(),
                   error = NULL
              FROM used u
             WHERE p.id = (
                     SELECT cand.id
                       FROM task_parts cand
                       JOIN tasks t ON t.id = cand.task_id
                      WHERE cand.status = 'queued'
                        AND t.status IN ('queued', 'running')
                        AND t.cancel_requested_at IS NULL
                        AND u.slots + cand.cpu_slots <= $3
                      ORDER BY (t.priority + LEAST(50, FLOOR(EXTRACT(EPOCH FROM (now() - t.created_at)) / $4))::int) DESC,
                               t.created_at ASC,
                               cand.idx ASC
                      FOR UPDATE OF cand SKIP LOCKED
                      LIMIT 1
                   )
         RETURNING p.id, p.task_id, p.idx, p.seed, p.points, p.params, p.cpu_slots, p.retries
            """,
            worker_id,
            attempt_id,
            capacity,
            aging,
        )
        if row is None:
            return None

        task = await conn.fetchrow(
            "SELECT kind, payload, attempt_limit, priority, title FROM tasks WHERE id = $1",
            row["task_id"],
        )
        if task is None:
            return None

        await conn.execute(
            """
            UPDATE tasks SET status = 'running', started_at = COALESCE(started_at, now()), updated_at = now()
             WHERE id = $1 AND status = 'queued'
            """,
            row["task_id"],
        )
        await conn.execute(
            """
            INSERT INTO attempts (id, task_id, part_id, worker_id, attempt_no, state)
            VALUES ($1, $2, $3, $4, $5, 'running')
            """,
            attempt_id,
            row["task_id"],
            row["id"],
            worker_id,
            row["retries"] + 1,
        )

    part = dict(row)
    part.update(
        {
            "attempt_id": attempt_id,
            "attempt_no": row["retries"] + 1,
            "attempt_limit": task["attempt_limit"],
            "kind": task["kind"],
            "params": row["params"] or {},
            "payload": task["payload"],
            "priority": task["priority"],
            "title": task["title"],
        }
    )
    return part


async def finish_part(
    pool: asyncpg.Pool,
    handler: TaskHandler,
    *,
    part_id: uuid.UUID,
    attempt_id: uuid.UUID,
    outcome: PartOutcome,
    duration_ms: int,
) -> str:
    """Фиксирует успешную часть. Устаревшая попытка не пишет результат."""
    async with transaction(pool) as conn:
        updated = await conn.fetchrow(
            """
            UPDATE task_parts
               SET status = 'done', metric = $3, weight = $4, detail = $5,
                   finished_at = now(), error = NULL
             WHERE id = $1 AND attempt_id = $2 AND status = 'running'
         RETURNING id, task_id
            """,
            part_id,
            attempt_id,
            outcome.metric,
            outcome.weight,
            dict(outcome.detail),
        )
        if updated is None:
            current = await conn.fetchrow("SELECT status, task_id FROM task_parts WHERE id = $1", part_id)
            if current is None:
                await conn.execute(
                    "UPDATE attempts SET state = 'stale', finished_at = now(), duration_ms = $2, error = $3 WHERE id = $1",
                    attempt_id,
                    duration_ms,
                    "часть удалена",
                )
                return "missing"
            if current["status"] == "canceled":
                await conn.execute(
                    """
                    UPDATE attempts SET state = 'canceled', finished_at = now(), duration_ms = $2,
                                        error = 'задача отменена'
                     WHERE id = $1 AND state = 'running'
                    """,
                    attempt_id,
                    duration_ms,
                )
                await finalize_task(conn, handler, current["task_id"])
                return "canceled"
            await conn.execute(
                """
                UPDATE attempts SET state = 'stale', finished_at = now(), duration_ms = $2,
                                    error = 'устаревшая попытка: часть уже закреплена за другой попыткой'
                 WHERE id = $1 AND state = 'running'
                """,
                attempt_id,
                duration_ms,
            )
            return "stale"

        await conn.execute(
            """
            UPDATE attempts SET state = 'succeeded', finished_at = now(), duration_ms = $2
             WHERE id = $1 AND state = 'running'
            """,
            attempt_id,
            duration_ms,
        )
        verdict = await finalize_task(conn, handler, updated["task_id"])
        return f"ok:{verdict}" if verdict else "ok"


async def fail_part(
    pool: asyncpg.Pool,
    handler: TaskHandler,
    *,
    part_id: uuid.UUID,
    attempt_id: uuid.UUID,
    error: str,
    duration_ms: int,
) -> str:
    """Ошибка вычисления: попытка ограничена, часть возвращается в очередь."""
    message = (error or "неизвестная ошибка")[:500]
    async with transaction(pool) as conn:
        part = await conn.fetchrow(
            "SELECT task_id, retries, attempt_limit, status FROM task_parts WHERE id = $1 FOR UPDATE",
            part_id,
        )
        if part is None:
            return "missing"
        await conn.execute(
            """
            UPDATE attempts SET state = 'failed', finished_at = now(), duration_ms = $2, error = $3
             WHERE id = $1 AND state = 'running'
            """,
            attempt_id,
            duration_ms,
            message,
        )
        exhausted = part["retries"] + 1 >= part["attempt_limit"]
        await conn.execute(
            """
            UPDATE task_parts
               SET status = CASE WHEN $3 THEN 'failed' ELSE 'queued' END,
                   retries = retries + 1,
                   worker_id = NULL, attempt_id = NULL, started_at = NULL,
                   error = $4
             WHERE id = $1 AND attempt_id = $2 AND status = 'running'
            """,
            part_id,
            attempt_id,
            exhausted,
            message,
        )
        if exhausted:
            await finalize_task(conn, handler, part["task_id"])
        return "failed" if exhausted else "requeued"


async def cancel_task(pool: asyncpg.Pool, handler: TaskHandler, task_id: uuid.UUID) -> dict[str, Any] | None:
    """Отмена: ожидающие части отменяются, выполняющиеся — дорабатывают.

    Частичные результаты остаются в task_parts, но в results не попадают.

    Порядок блокировок — сначала части, затем задача: тот же порядок
    используют захват и фиксация результата, поэтому deadlock исключён.
    """
    async with transaction(pool) as conn:
        # 1) отменяем только ожидающие части; выполняющиеся доработают сами
        outcome = await conn.execute(
            """
            UPDATE task_parts
               SET status = 'canceled', finished_at = now(), error = 'отменено пользователем'
             WHERE task_id = $1 AND status = 'queued'
            """,
            task_id,
        )
        canceled_parts = int(outcome.split()[-1]) if outcome.split() else 0

        # 2) состояние задачи читаем без блокировки, чтобы не разворачивать порядок
        task = await conn.fetchrow("SELECT id, status FROM tasks WHERE id = $1", task_id)
        if task is None:
            return None
        if task["status"] in ("completed", "failed", "canceled"):
            return {"id": str(task_id), "status": task["status"], "changed": False}

        # 3) помечаем запрос отмены и блокируем строку задачи
        await conn.execute(
            """
            UPDATE tasks
               SET cancel_requested_at = COALESCE(cancel_requested_at, now()),
                   status = CASE WHEN status = 'running' THEN 'cancelling' ELSE status END,
                   updated_at = now()
             WHERE id = $1
            """,
            task_id,
        )

        # 4) собираем итог: canceled, если работа не успела завершиться
        verdict = await finalize_task(conn, handler, task_id)
        return {
            "id": str(task_id),
            "status": verdict or "cancelling",
            "changed": True,
            "canceled_parts": canceled_parts,
        }


async def set_priority(pool: asyncpg.Pool, task_id: uuid.UUID, priority: int) -> dict[str, Any] | None:
    return await fetch_one(
        pool,
        """
        UPDATE tasks SET priority = $2, updated_at = now()
         WHERE id = $1 AND status IN ('queued', 'running')
        RETURNING id, priority, status
        """,
        task_id,
        priority,
    )


# ==================================================================== сборка итога
async def finalize_task(conn: asyncpg.Connection, handler: TaskHandler, task_id: uuid.UUID) -> str | None:
    """Собирает итог. Вызывается под блокировкой строки задачи (или без неё).

    Возвращает 'completed' | 'canceled' | 'failed' | None (ещё есть части).
    """
    task = await conn.fetchrow("SELECT * FROM tasks WHERE id = $1 FOR UPDATE", task_id)
    if task is None or task["status"] in ("completed", "failed", "canceled"):
        return None

    counts = await conn.fetchrow(
        """
        SELECT count(*)::int AS total,
               count(*) FILTER (WHERE status = 'done')::int AS done,
               count(*) FILTER (WHERE status IN ('queued', 'running'))::int AS active
          FROM task_parts WHERE task_id = $1
        """,
        task_id,
    )
    assert counts is not None
    if counts["active"] > 0:
        return None

    if counts["total"] > 0 and counts["done"] == counts["total"]:
        rows = await conn.fetch(
            "SELECT idx, metric, weight, detail FROM task_parts WHERE task_id = $1 ORDER BY idx",
            task_id,
        )
        outcomes = [
            PartOutcome(
                index=row["idx"],
                metric=row["metric"] or 0,
                weight=row["weight"] or 0,
                detail=row["detail"] or {},
            )
            for row in rows
        ]
        combined = handler.combine(outcomes)
        attempt_id = await conn.fetchval(
            """
            SELECT id FROM attempts WHERE task_id = $1 AND state = 'succeeded'
             ORDER BY finished_at DESC NULLS LAST LIMIT 1
            """,
            task_id,
        ) or uuid.uuid4()
        updated = await conn.fetchrow(
            """
            UPDATE tasks
               SET status = 'completed', result = $2, total_hits = $3, total_points = $4,
                   error = NULL, finished_at = now(), updated_at = now()
             WHERE id = $1 AND status = ANY($5)
         RETURNING id
            """,
            task_id,
            combined,
            combined["metric"],
            combined["weight"],
            list(FINALIZABLE),
        )
        if updated is None:
            return None
        await conn.execute(
            """
            INSERT INTO results (task_id, attempt_id, metric, weight, value)
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (task_id) DO NOTHING
            """,
            task_id,
            attempt_id,
            combined["metric"],
            combined["weight"],
            float(combined["value"]),
        )
        return "completed"

    partial = await conn.fetchrow(
        """
        SELECT COALESCE(sum(metric), 0)::bigint AS metric,
               COALESCE(sum(weight), 0)::bigint AS weight,
               count(*)::int AS done
          FROM task_parts WHERE task_id = $1 AND status = 'done'
        """,
        task_id,
    )
    assert partial is not None

    if task["cancel_requested_at"] is not None:
        result = {
            "partial": True,
            "canceled": True,
            "metric": partial["metric"],
            "weight": partial["weight"],
            "parts_done": partial["done"],
            "parts_total": counts["total"],
        }
        await conn.execute(
            """
            UPDATE tasks SET status = 'canceled', result = $2, finished_at = now(), updated_at = now()
             WHERE id = $1 AND status = ANY($3)
            """,
            task_id,
            result,
            list(FINALIZABLE),
        )
        return "canceled"

    error = await conn.fetchval(
        """
        SELECT COALESCE(
            (SELECT string_agg(e, '; ' ORDER BY e)
               FROM (SELECT DISTINCT error AS e FROM task_parts WHERE task_id = $1 AND error IS NOT NULL) d),
            'не все части завершились')
        """,
        task_id,
    )
    await conn.execute(
        """
        UPDATE tasks SET status = 'failed', error = $2, finished_at = now(), updated_at = now()
         WHERE id = $1 AND status = ANY($3)
        """,
        task_id,
        error,
        list(FINALIZABLE),
    )
    return "failed"


# ============================================================ восстановление
async def reap(pool: asyncpg.Pool, settings: Settings) -> dict[str, int]:
    """Возвращает незавершённые задачи в обработку после отказа воркера.

    Работает в API-процессе с интервалом reaper_interval_s.
    """
    # asyncpg кодирует timedelta в interval; строка ему не подходит.
    timeout = timedelta(seconds=settings.worker_heartbeat_timeout_s)
    counts = {"lost_workers": 0, "requeued": 0, "repaired": 0}

    async with transaction(pool) as conn:
        lost = await conn.fetch(
            """
            UPDATE workers SET status = 'lost'
             WHERE status IN ('starting', 'idle', 'busy')
               AND last_heartbeat < now() - $1::interval
         RETURNING id
            """,
            timeout,
        )
        counts["lost_workers"] = len(lost)

        requeued = await conn.fetch(
            """
            WITH lost_attempts AS (
                SELECT a.id AS attempt_id, p.id AS part_id, p.retries, t.attempt_limit
                  FROM attempts a
                  JOIN task_parts p ON p.id = a.part_id
                  JOIN tasks t ON t.id = p.task_id
                  LEFT JOIN workers w ON w.id = a.worker_id
                 WHERE a.state = 'running'
                   AND p.status = 'running'
                   AND (w.id IS NULL OR w.last_heartbeat < now() - $1::interval)
                 FOR UPDATE OF a, p SKIP LOCKED
            ), moved AS (
                UPDATE task_parts p
                   SET status = CASE WHEN p.retries + 1 >= l.attempt_limit THEN 'failed' ELSE 'queued' END,
                       retries = p.retries + 1,
                       worker_id = NULL, attempt_id = NULL, started_at = NULL,
                       error = CASE WHEN p.retries + 1 >= l.attempt_limit
                                    THEN 'превышен лимит попыток после потери воркера'
                                    ELSE 'возврат в очередь: воркер перестал отвечать' END
                  FROM lost_attempts l
                 WHERE p.id = l.part_id
             RETURNING p.id
            )
            UPDATE attempts a
               SET state = 'lost', finished_at = now(), error = 'потеря воркера: heartbeat устарел'
              FROM lost_attempts l
             WHERE a.id = l.attempt_id
            """,
            timeout,
        )
        counts["requeued"] = len(requeued)

        candidates = await conn.fetch(
            """
            SELECT t.id, t.kind
              FROM tasks t
             WHERE t.status IN ('queued', 'running', 'cancelling')
               AND NOT EXISTS (
                   SELECT 1 FROM task_parts p
                    WHERE p.task_id = t.id AND p.status IN ('queued', 'running')
               )
            """
        )
        for row in candidates:
            try:
                handler = get_handler(row["kind"])
            except KeyError:
                continue
            if await finalize_task(conn, handler, row["id"]) is not None:
                counts["repaired"] += 1

    return counts


# ================================================================== статистика
SQL_REPORTS: list[dict[str, str]] = [
    {
        "key": "status_counts",
        "title": "Число задач по состояниям",
        "sql": "SELECT status, count(*) AS tasks FROM tasks GROUP BY status ORDER BY tasks DESC",
    },
    {
        "key": "avg_duration",
        "title": "Среднее время выполнения",
        "sql": (
            "SELECT status, count(*) AS tasks, "
            "round(avg(EXTRACT(EPOCH FROM (finished_at - started_at)))::numeric, 3) AS avg_seconds "
            "FROM tasks WHERE started_at IS NOT NULL AND finished_at IS NOT NULL "
            "GROUP BY status ORDER BY avg_seconds DESC"
        ),
    },
    {
        "key": "error_share",
        "title": "Доля ошибок",
        "sql": (
            "SELECT count(*) AS total, "
            "(count(*) FILTER (WHERE status = 'failed'))::int AS failed, "
            "round(100.0 * (count(*) FILTER (WHERE status = 'failed')) "
            "/ NULLIF(count(*), 0)::numeric, 2) AS error_percent "
            "FROM tasks"
        ),
    },
    {
        "key": "per_worker",
        "title": "Число выполненных задач по воркерам",
        "sql": (
            "SELECT w.id, w.cpu_slots, w.status, "
            "(count(DISTINCT p.task_id) FILTER (WHERE p.status = 'done'))::int AS tasks_done, "
            "(count(p.id) FILTER (WHERE p.status = 'done'))::int AS parts_done, "
            "(count(p.id) FILTER (WHERE p.status = 'failed'))::int AS parts_failed, "
            "round((avg(EXTRACT(EPOCH FROM (p.finished_at - p.started_at)) * 1000) "
            "FILTER (WHERE p.status = 'done'))::numeric, 1) AS avg_part_ms "
            "FROM workers w LEFT JOIN task_parts p ON p.worker_id = w.id "
            "GROUP BY w.id, w.cpu_slots, w.status ORDER BY w.id"
        ),
    },
    {
        "key": "attempts_history",
        "title": "История попыток и их исходы",
        "sql": (
            "SELECT a.attempt_no, a.state, a.worker_id, "
            "round(EXTRACT(EPOCH FROM (coalesce(a.finished_at, now()) - a.started_at)) * 1000)::bigint AS ms, "
            "left(coalesce(a.error, ''), 60) AS error "
            "FROM attempts a ORDER BY a.started_at DESC LIMIT 50"
        ),
    },
    {
        "key": "queue_wait",
        "title": "Ожидание в очереди, секунды",
        "sql": (
            "SELECT count(*) AS started_tasks, "
            "round(avg(EXTRACT(EPOCH FROM (started_at - created_at)))::numeric, 3) AS avg_wait, "
            "round(percentile_cont(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (started_at - created_at)))::numeric, 3) AS p50_wait, "
            "round(max(EXTRACT(EPOCH FROM (started_at - created_at)))::numeric, 3) AS max_wait "
            "FROM tasks WHERE started_at IS NOT NULL"
        ),
    },
    {
        "key": "retries",
        "title": "Повторные попытки по частям",
        "sql": "SELECT retries, count(*) AS parts FROM task_parts GROUP BY retries ORDER BY retries",
    },
    {
        "key": "capacity",
        "title": "Занятость CPU-слотов воркеров",
        "sql": (
            "SELECT w.id, w.cpu_slots, "
            "COALESCE((sum(p.cpu_slots) FILTER (WHERE p.status = 'running')), 0)::int AS used_slots, "
            "w.cpu_slots - COALESCE((sum(p.cpu_slots) FILTER (WHERE p.status = 'running')), 0)::int AS free_slots "
            "FROM workers w LEFT JOIN task_parts p ON p.worker_id = w.id "
            "GROUP BY w.id, w.cpu_slots ORDER BY w.id"
        ),
    },
]


async def run_reports(pool: asyncpg.Pool) -> list[dict[str, Any]]:
    reports: list[dict[str, Any]] = []
    for report in SQL_REPORTS:
        try:
            rows = await fetch_all(pool, report["sql"])
        except asyncpg.PostgresError as exc:  # отчёт не должен ронять API
            rows = []
            report = {**report, "error": str(exc).strip()}
        reports.append({**report, "rows": rows, "row_count": len(rows)})
    return reports


async def status_counts(pool: asyncpg.Pool) -> list[dict[str, Any]]:
    return await fetch_all(
        pool,
        """
        SELECT status, count(*) AS tasks,
               COALESCE(sum(part_count), 0)::bigint AS parts
          FROM tasks GROUP BY status ORDER BY tasks DESC
        """,
    )


async def performance(pool: asyncpg.Pool) -> dict[str, Any]:
    row = await fetch_one(
        pool,
        """
        SELECT count(*) AS total,
               (count(*) FILTER (WHERE status = 'completed'))::int AS completed,
               (count(*) FILTER (WHERE status = 'failed'))::int AS failed,
               (count(*) FILTER (WHERE status = 'canceled'))::int AS canceled,
               round((avg(EXTRACT(EPOCH FROM (finished_at - started_at)))
                      FILTER (WHERE status = 'completed'))::numeric, 3) AS avg_duration_s,
               round((percentile_cont(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (finished_at - started_at)))
                      FILTER (WHERE status = 'completed'))::numeric, 3) AS p50_duration_s,
               round(avg(EXTRACT(EPOCH FROM (started_at - created_at)))::numeric, 3) AS avg_wait_s,
               round(100.0 * (count(*) FILTER (WHERE status = 'failed'))
                     / NULLIF(count(*), 0)::numeric, 2) AS error_percent
          FROM tasks
        """,
    )
    return row or {}


async def per_worker(pool: asyncpg.Pool) -> list[dict[str, Any]]:
    return await fetch_all(
        pool,
        """
        SELECT w.id, w.host, w.status, w.cpu_slots, w.concurrency, w.last_heartbeat,
               EXTRACT(EPOCH FROM (now() - w.last_heartbeat))::numeric AS heartbeat_age_s,
               COALESCE((sum(p.cpu_slots) FILTER (WHERE p.status = 'running')), 0)::int AS used_slots,
               (count(p.id) FILTER (WHERE p.status = 'done'))::int AS parts_done,
               (count(p.id) FILTER (WHERE p.status = 'failed'))::int AS parts_failed,
               (count(DISTINCT p.task_id) FILTER (WHERE p.status = 'done'))::int AS tasks_done
          FROM workers w
          LEFT JOIN task_parts p ON p.worker_id = w.id
         GROUP BY w.id, w.host, w.status, w.cpu_slots, w.concurrency, w.last_heartbeat
         ORDER BY w.id
        """,
    )


async def queue_metrics(pool: asyncpg.Pool) -> dict[str, Any]:
    queue = await fetch_one(
        pool,
        """
        SELECT (SELECT count(*) FROM tasks WHERE status = 'queued') AS queued_tasks,
               (SELECT count(*) FROM tasks WHERE status IN ('running', 'cancelling')) AS active_tasks,
               (SELECT count(*) FROM task_parts WHERE status = 'queued') AS queued_parts,
               (SELECT count(*) FROM task_parts WHERE status = 'running') AS running_parts,
               (SELECT COALESCE(sum(cpu_slots), 0) FROM task_parts WHERE status = 'running') AS used_slots,
               (SELECT COALESCE(sum(cpu_slots), 0) FROM workers WHERE status <> 'stopped') AS cluster_slots,
               (SELECT COALESCE(sum(retries), 0) FROM task_parts) AS total_retries,
               (SELECT count(*) FROM attempts) AS total_attempts,
               (SELECT count(*) FROM attempts WHERE state IN ('lost', 'stale')) AS broken_attempts
        """,
    )
    return queue or {}


async def wait_metrics(pool: asyncpg.Pool) -> dict[str, Any]:
    return await fetch_one(
        pool,
        """
        SELECT round(avg(EXTRACT(EPOCH FROM (started_at - created_at)))::numeric, 3) AS avg_wait_s,
               round(percentile_cont(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (started_at - created_at)))::numeric, 3) AS p50_wait_s,
               round(avg(EXTRACT(EPOCH FROM (finished_at - started_at)))::numeric, 3) AS avg_duration_s,
               round(max(EXTRACT(EPOCH FROM (finished_at - started_at)))::numeric, 3) AS max_duration_s
          FROM tasks WHERE started_at IS NOT NULL AND finished_at IS NOT NULL
        """,
    ) or {}


# ========================================================== планы выполнения
NEXT_PART_EXPLAIN = """
SELECT p.id
  FROM task_parts p
  JOIN tasks t ON t.id = p.task_id
 WHERE p.status = 'queued'
   AND t.status IN ('queued', 'running')
 ORDER BY (t.priority + LEAST(50, FLOOR(EXTRACT(EPOCH FROM (now() - t.created_at)) / {aging}))::int) DESC,
          t.created_at ASC,
          p.idx ASC
 LIMIT 5
"""


async def explain_next_part(pool: asyncpg.Pool, settings: Settings) -> dict[str, Any]:
    """План запроса выбора следующей части: до (индексы выключены) и после."""
    query = NEXT_PART_EXPLAIN.format(aging=int(settings.priority_aging_seconds))
    plans: dict[str, list[str]] = {}
    async with pool.acquire() as conn:
        for label, indexscan in (("before", "off"), ("after", "on")):
            try:
                await conn.execute(f"SET enable_indexscan = {indexscan}")
                await conn.execute(f"SET enable_bitmapscan = {indexscan}")
                rows = await conn.fetch(f"EXPLAIN (ANALYZE, BUFFERS) {query}")
                plans[label] = [row["QUERY PLAN"] for row in rows]
            finally:
                await conn.execute("RESET enable_indexscan")
                await conn.execute("RESET enable_bitmapscan")
    return {
        "sql": query.strip(),
        "note": (
            "'before' — индексы отключены (эквивалент состояния только с миграцией 001), "
            "'after' — с миграцией 002 (idx_parts_claim_queue, idx_tasks_claim_order)."
        ),
        "plans": plans,
    }
