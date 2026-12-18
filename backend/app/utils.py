"""Общие вспомогательные функции backend."""

from __future__ import annotations

import asyncio
import os
import socket
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def uptime_seconds(started: float) -> float:
    return round(asyncio.get_event_loop().time() - started, 3)


def socket_hostname() -> str:
    return socket.gethostname()


def os_getpid() -> int:
    return os.getpid()


def rows_to_dicts(rows: Sequence[Any]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]
