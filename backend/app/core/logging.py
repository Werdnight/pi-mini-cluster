"""Настройка logging: консоль + файл с ротацией по размеру."""

from __future__ import annotations

import logging
import logging.handlers
import tempfile
from pathlib import Path

from app.core.settings import Settings

_FORMAT = "%(asctime)s.%(msecs)03d %(levelname)-7s [%(name)s] task=%(task_id)s %(message)s"
_DATEFMT = "%Y-%m-%d %H:%M:%S"


class TaskIdFilter(logging.Filter):
    """Гарантирует, что поле task_id есть в каждой записи."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "task_id"):
            record.task_id = "-"
        return True


class TaskFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        if not hasattr(record, "task_id"):
            record.task_id = "-"
        return super().format(record)


def build_handlers(settings: Settings) -> list[logging.Handler]:
    """Формирует обработчики: RotatingFileHandler (ротация) + StreamHandler."""
    handlers: list[logging.Handler] = []

    # Если каталог недоступен (локальный запуск без прав), не роняем процесс:
    # пишем во временный каталог. В контейнере /var/log/cluster создаёт Dockerfile.
    log_dir = Path(settings.log_dir)
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        probe = log_dir / f".{settings.log_filename}.probe"
        probe.write_text("", encoding="utf-8")
        probe.unlink(missing_ok=True)
    except OSError:
        log_dir = Path(tempfile.gettempdir()) / "cluster-logs"
        log_dir.mkdir(parents=True, exist_ok=True)

    file_handler = logging.handlers.RotatingFileHandler(
        filename=log_dir / settings.log_filename,
        maxBytes=settings.log_max_bytes,
        backupCount=settings.log_backup_count,
        encoding="utf-8",
        delay=False,
    )
    handlers.append(file_handler)

    stream = logging.StreamHandler()
    handlers.append(stream)
    return handlers


def configure_logging(settings: Settings, *, name: str | None = None) -> logging.Logger:
    """Идемпотентная настройка логирования (вызывается и в API, и в воркере)."""
    root = logging.getLogger()
    root.setLevel(settings.log_level)

    formatter = TaskFormatter(_FORMAT, datefmt=_DATEFMT)

    # При повторном вызове (reload / второй сервис в одном процессе) не плодим хендлеры.
    already_configured = any(isinstance(h, logging.handlers.RotatingFileHandler) for h in root.handlers)
    if not already_configured:
        for handler in build_handlers(settings):
            handler.setFormatter(formatter)
            handler.addFilter(TaskIdFilter())
            root.addHandler(handler)
    else:
        for handler in root.handlers:
            handler.setFormatter(formatter)

    # Убираем дублирующие выводы от uvicorn-логгеров.
    logging.getLogger("uvicorn.access").handlers = []
    logging.getLogger("uvicorn.access").propagate = False

    logger = logging.getLogger(name or "cluster")
    logger.debug("Логирование настроено: level=%s dir=%s", settings.log_level, settings.log_dir)
    return logger


def log_event(logger: logging.Logger, task_id: object, message: str, **fields: object) -> None:
    """Единый формат события с идентификатором задачи (требование уровня 3)."""
    suffix = " ".join(f"{key}={value}" for key, value in fields.items())
    record = {"task_id": str(task_id)}
    logger.info("%s%s", message, f" {suffix}" if suffix else "", extra=record)
