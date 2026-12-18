"""Конфигурация приложения.

Все переменные окружения описываются здесь через pydantic-settings.
Пример без действующих секретов лежит в ``.env.example``.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- База данных -----------------------------------------------------
    database_url: str = "postgresql://postgres:postgres@db:5432/cluster_db"
    db_pool_min_size: int = Field(default=2, ge=1)
    db_pool_max_size: int = Field(default=10, ge=1)
    db_command_timeout_s: float = Field(default=30.0, gt=0)

    # --- API -------------------------------------------------------------
    api_host: str = "0.0.0.0"
    api_port: int = Field(default=8000, ge=1, le=65535)
    api_title: str = "Мини-кластер вычислительных задач"
    cors_origins: str = "*"

    # --- Воркер ----------------------------------------------------------
    worker_id: str = ""  # пусто -> hostname контейнера
    worker_cpu_slots: int = Field(default=4, ge=1, description="Ёмкость CPU-слотов воркера")
    worker_concurrency: int = Field(default=2, ge=1, description="Части, выполняемые одновременно")
    worker_poll_interval_s: float = Field(default=0.25, gt=0)
    worker_heartbeat_interval_s: float = Field(default=2.0, gt=0)
    worker_heartbeat_timeout_s: float = Field(default=12.0, gt=0)
    worker_shutdown_grace_s: float = Field(default=20.0, ge=0)

    # --- Диспетчер / очередь ---------------------------------------------
    reaper_interval_s: float = Field(default=3.0, gt=0)
    max_attempts: int = Field(default=3, ge=1, description="Лимит повторных попыток части")
    default_chunk_points: int = Field(default=200_000, ge=1000, description="Размер части (точек)")
    priority_aging_seconds: float = Field(
        default=30.0, gt=0, description="Сколько секунд добавляет 1 балл приоритета (анти-голодание)"
    )

    # --- Логирование (ротация) -------------------------------------------
    log_level: str = "INFO"
    log_dir: Path = Path("/var/log/cluster")
    log_filename: str = "cluster.log"
    log_max_bytes: int = Field(default=5 * 1024 * 1024, ge=1024, description="Максимальный размер файла лога")
    log_backup_count: int = Field(default=3, ge=0, description="Сколько ротированных файлов хранить")

    @field_validator("log_level")
    @classmethod
    def _upper_level(cls, value: str) -> str:
        level = value.upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(f"Недопустимый уровень логирования: {value}")
        return level

    @property
    def resolved_worker_id(self) -> str:
        import socket

        return self.worker_id.strip() or socket.gethostname()

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Единственный экземпляр настроек (кэшируется на процесс)."""
    return Settings()


def reset_settings_cache() -> None:
    """Сбрасывает кэш — нужно только в тестах."""
    get_settings.cache_clear()
