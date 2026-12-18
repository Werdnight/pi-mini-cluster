"""Воркер: атомарный выбор частей из PostgreSQL-очереди и их выполнение.

Один процесс = один воркер кластера. Запуск: ``python -m app.tasks.worker``.
Ёмкость CPU-слотов контролируется на стороне БД (см. repository.claim_part),
локально —Semaphore в виде счётчика одновременных частей.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import time
from typing import Any

from app.core.logging import configure_logging
from app.core.settings import Settings, get_settings
from app.db import repository as repo
from app.db.pool import create_pool
from app.tasks.handlers import get_handler
from app.tasks.protocol import PartSpec

logger = logging.getLogger("cluster.worker")


async def heartbeat_loop(pool: Any, settings: Settings, state: dict[str, Any]) -> None:
    """Периодически подтверждает жизнь воркера; таймаут = потеря воркера."""
    while not state["shutdown"].is_set():
        status = "busy" if state["inflight"] else "idle"
        try:
            await repo.heartbeat(pool, settings.resolved_worker_id, status)
        except Exception:
            logger.warning("heartbeat failed", exc_info=True)
        try:
            await asyncio.wait_for(state["shutdown"].wait(), timeout=settings.worker_heartbeat_interval_s)
        except TimeoutError:
            continue


async def process_part(pool: Any, settings: Settings, part: dict[str, Any], state: dict[str, Any]) -> None:
    """Одна часть: вычисление вне транзакции, фиксация — короткой транзакцией."""
    task_id = str(part["task_id"])
    extra = {"task_id": task_id}
    handler = get_handler(part["kind"])
    spec = PartSpec(index=part["idx"], seed=part["seed"], weight=part["points"], params=part["params"])
    started = time.perf_counter()
    state["inflight"] += 1
    logger.info(
        "part start idx=%d attempt=%d/%d slots=%d seed=%d points=%d",
        part["idx"],
        part["attempt_no"],
        part["attempt_limit"],
        part["cpu_slots"],
        part["seed"],
        part["points"],
        extra=extra,
    )
    try:
        outcome = await asyncio.to_thread(handler.run_part, spec)
        duration_ms = int((time.perf_counter() - started) * 1000)
        verdict = await repo.finish_part(
            pool,
            handler,
            part_id=part["id"],
            attempt_id=part["attempt_id"],
            outcome=outcome,
            duration_ms=duration_ms,
        )
        logger.info(
            "part done verdict=%s duration_ms=%d metric=%d weight=%d",
            verdict,
            duration_ms,
            outcome.metric,
            outcome.weight,
            extra=extra,
        )
    except asyncio.CancelledError:
        duration_ms = int((time.perf_counter() - started) * 1000)
        try:
            await repo.fail_part(
                pool,
                handler,
                part_id=part["id"],
                attempt_id=part["attempt_id"],
                error="воркер останавливается: часть возвращена в очередь",
                duration_ms=duration_ms,
            )
            logger.warning("part requeued on shutdown idx=%d", part["idx"], extra=extra)
        except Exception:
            logger.exception("failed to requeue part on shutdown", extra=extra)
        raise
    except Exception as exc:
        duration_ms = int((time.perf_counter() - started) * 1000)
        message = f"{type(exc).__name__}: {exc}"
        try:
            verdict = await repo.fail_part(
                pool,
                handler,
                part_id=part["id"],
                attempt_id=part["attempt_id"],
                error=message,
                duration_ms=duration_ms,
            )
            logger.error("part failed verdict=%s error=%s", verdict, message, extra=extra)
        except Exception:
            logger.exception("cannot record part failure", extra=extra)
    finally:
        state["inflight"] -= 1


async def worker_loop(settings: Settings, stop: asyncio.Event, shutdown: asyncio.Event) -> None:
    pool = await create_pool(settings)
    worker = await repo.register_worker(pool, settings, status="idle")
    state: dict[str, Any] = {"inflight": 0, "stop": stop, "shutdown": shutdown}
    logger.info(
        "worker online id=%s cpu_slots=%d concurrency=%d pid=%s",
        worker.get("id"),
        settings.worker_cpu_slots,
        settings.worker_concurrency,
        worker.get("pid"),
    )

    heartbeat_task = asyncio.create_task(heartbeat_loop(pool, settings, state))
    running: set[asyncio.Task[None]] = set()

    try:
        while not stop.is_set():
            if len(running) < settings.worker_concurrency:
                part = await repo.claim_part(pool, settings, capacity=settings.worker_cpu_slots)
                if part is None:
                    await asyncio.sleep(settings.worker_poll_interval_s)
                    continue
                task = asyncio.create_task(process_part(pool, settings, part, state))
                running.add(task)
                task.add_done_callback(running.discard)
                continue
            await asyncio.wait(running, timeout=0.1, return_when=asyncio.FIRST_COMPLETED)
    finally:
        # --- корректная остановка ---------------------------------------
        shutdown.set()
        if running:
            logger.info("draining %d in-flight parts (grace=%.1fs)", len(running), settings.worker_shutdown_grace_s)
            _done, pending = await asyncio.wait(running, timeout=settings.worker_shutdown_grace_s)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
        heartbeat_task.cancel()
        await asyncio.gather(heartbeat_task, return_exceptions=True)
        try:
            await repo.unregister_worker(pool, settings.resolved_worker_id)
            logger.info("worker stopped id=%s", settings.resolved_worker_id)
        except Exception:
            logger.exception("cannot unregister worker")
        await pool.close()


async def amain() -> None:
    settings = get_settings()
    configure_logging(settings, name="cluster.worker")

    stop = asyncio.Event()
    shutdown = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # pragma: no cover (Windows)
            signal.signal(sig, lambda *_: stop.set())

    logger.info(
        "worker boot id=%s slots=%d concurrency=%d max_attempts=%d",
        settings.resolved_worker_id,
        settings.worker_cpu_slots,
        settings.worker_concurrency,
        settings.max_attempts,
    )
    await worker_loop(settings, stop, shutdown)


def main() -> None:
    asyncio.run(amain())


if __name__ == "__main__":
    main()
