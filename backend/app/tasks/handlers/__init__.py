"""Реестр обработчиков: импорт модулей активирует регистрацию."""

from __future__ import annotations

from app.tasks.handlers import monte_carlo_pi, sum_squares  # noqa: F401  (импорт = регистрация)
from app.tasks.protocol import all_handlers, describe_handler, get_handler, register

__all__ = ["all_handlers", "describe_handler", "get_handler", "register"]
