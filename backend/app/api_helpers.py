"""Сбор и отдача метрик кластера (JSON + Prometheus text)."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from app import repository as repo


async def metrics_payload(pool: Any) -> dict[str, Any]:
    queue = await repo.queue_metrics(pool)
    performance = await repo.performance(pool)
    timing = await repo.wait_metrics(pool)
    workers = await repo.per_worker(pool)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "queue": queue,
        "performance": performance,
        "timing": timing,
        "workers": workers,
    }


def render_prometheus(metrics: Mapping[str, Any]) -> str:
    """Текстовый формат Prometheus — чистая функция, без внешних библиотек."""
    out: list[str] = []

    def add(
        name: str,
        help_text: str,
        kind: str,
        value: Any,
        labels: Mapping[str, str] | None = None,
    ) -> None:
        out.append(f"# HELP {name} {help_text}")
        out.append(f"# TYPE {name} {kind}")
        label_str = ""
        if labels:
            label_str = "{" + ",".join(f'{key}="{item}"' for key, item in labels.items()) + "}"
        out.append(f"{name}{label_str} {0 if value is None else value}")

    queue = metrics.get("queue", {})
    performance = metrics.get("performance", {})
    timing = metrics.get("timing", {})

    add("cluster_queued_tasks", "Tasks waiting in queue", "gauge", queue.get("queued_tasks"))
    add("cluster_active_tasks", "Tasks currently running", "gauge", queue.get("active_tasks"))
    add("cluster_queued_parts", "Parts waiting in queue", "gauge", queue.get("queued_parts"))
    add("cluster_running_parts", "Parts being computed", "gauge", queue.get("running_parts"))
    add("cluster_used_cpu_slots", "CPU slots occupied by running parts", "gauge", queue.get("used_slots"))
    add("cluster_total_cpu_slots", "CPU slots declared by workers", "gauge", queue.get("cluster_slots"))
    add("cluster_total_retries", "Total part retries", "counter", queue.get("total_retries"))
    add("cluster_total_attempts", "Total execution attempts", "counter", queue.get("total_attempts"))
    add("cluster_broken_attempts", "Lost or stale attempts", "counter", queue.get("broken_attempts"))
    add("cluster_tasks_total", "Tasks by state", "gauge", performance.get("total"))
    add("cluster_tasks_completed", "Completed tasks", "counter", performance.get("completed"))
    add("cluster_tasks_failed", "Failed tasks", "counter", performance.get("failed"))
    add("cluster_avg_wait_seconds", "Average time in queue", "gauge", timing.get("avg_wait_s"))
    add("cluster_avg_duration_seconds", "Average execution time", "gauge", timing.get("avg_duration_s"))
    add("cluster_error_percent", "Share of failed tasks, %", "gauge", performance.get("error_percent"))

    for worker in metrics.get("workers", []):
        labels = {"worker": str(worker.get("id"))}
        add("cluster_worker_cpu_slots", "Worker CPU capacity", "gauge", worker.get("cpu_slots"), labels)
        add("cluster_worker_used_slots", "Worker slots in use", "gauge", worker.get("used_slots"), labels)
        add("cluster_worker_parts_done", "Parts finished by worker", "counter", worker.get("parts_done"), labels)
        add("cluster_worker_parts_failed", "Parts failed on worker", "counter", worker.get("parts_failed"), labels)

    return "\n".join(out) + "\n"


async def prometheus_text(pool: Any) -> str:
    return render_prometheus(await metrics_payload(pool))


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def uptime_seconds(started: float) -> float:
    return round(asyncio.get_event_loop().time() - started, 3)
