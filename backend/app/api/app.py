"""FastAPI-приложение: приём задач, состояния, результаты, метрики.

Вся работа с базой данных выполняется здесь (серверная часть); frontend —
только web-интерфейс поверх этого API.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute

from app.api.metrics import metrics_payload, render_prometheus
from app.api.routes import router as api_router
from app.api.schemas import HandlerDescription, HealthResponse
from app.cli.migrate import apply_migrations
from app.core.logging import configure_logging
from app.core.settings import Settings, get_settings
from app.db import repository as repo
from app.db.pool import create_pool, fetch_value
from app.tasks.handlers import all_handlers, describe_handler

logger = logging.getLogger("cluster.api")

VERSION = "1.0.0"

__all__ = ["app", "create_app", "metrics_payload", "render_prometheus"]


async def reaper_loop(pool: Any, settings: Settings) -> None:
    """Обнаружение потери воркера и возврат незавершённых частей в очередь."""
    while True:
        try:
            counts = await repo.reap(pool, settings)
            if any(counts.values()):
                logger.info(
                    "reap lost_workers=%d requeued=%d repaired=%d",
                    counts["lost_workers"],
                    counts["requeued"],
                    counts["repaired"],
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("reaper iteration failed")
        await asyncio.sleep(settings.reaper_interval_s)


def operation_id(route: APIRoute) -> str:
    """Чистые имена операций (create_task, stats_sql, ...) — их же генерирует
    orval на frontend в виде хуков useCreateTask, useStatsSql и т.д."""
    return route.name


def create_app() -> FastAPI:
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        configure_logging(settings, name="cluster.api")
        logger.info("api starting: db=%s log_dir=%s", settings.database_url.split("@")[-1], settings.log_dir)
        pool = await create_pool(settings)
        app.state.pool = pool
        app.state.settings = settings
        try:
            applied = await apply_migrations(settings.database_url)
            logger.info("migrations applied on startup: %s", applied or "already up-to-date")
        except Exception:
            logger.exception("migration failed — продолжаем с текущей схемой")
        reaper = asyncio.create_task(reaper_loop(pool, settings))
        try:
            yield
        finally:
            reaper.cancel()
            await asyncio.gather(reaper, return_exceptions=True)
            await pool.close()
            logger.info("api stopped")

    app = FastAPI(
        title=settings.api_title,
        version=VERSION,
        description=(
            "Учебная модель вычислительного кластера: приём задач, очередь в PostgreSQL, "
            "распределённое выполнение частей, метрики и планы запросов."
        ),
        lifespan=lifespan,
        generate_unique_id_function=operation_id,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(api_router)

    @app.get("/metrics", tags=["metrics"], include_in_schema=False)
    async def prometheus_endpoint(request: Request) -> Any:
        from fastapi.responses import PlainTextResponse

        text = render_prometheus(await metrics_payload(request.app.state.pool))
        return PlainTextResponse(text, media_type="text/plain; version=0.0.4")

    @app.get("/api/health", tags=["service"], response_model=HealthResponse)
    async def health(request: Request) -> HealthResponse:
        pool = request.app.state.pool
        try:
            await fetch_value(pool, "SELECT 1")
            migrations = await fetch_value(pool, "SELECT count(*) FROM schema_migrations")
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"база данных недоступна: {exc}") from exc
        return HealthResponse(
            status="ok",
            version=VERSION,
            database="reachable",
            migrations=int(migrations or 0),
            handlers=[handler.kind for handler in all_handlers()],
        )

    @app.get("/api/handlers", tags=["meta"], response_model=list[HandlerDescription])
    async def handlers() -> list[HandlerDescription]:
        """Описание обработчиков: frontend строит форму создания задачи из schema."""
        return [HandlerDescription.model_validate(describe_handler(handler)) for handler in all_handlers()]

    return app


app = create_app()
