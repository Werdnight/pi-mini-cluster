"""Дымовой прогон поднятого стека: задача считается, итог сходится."""

from __future__ import annotations

import json
import os
import time
import urllib.request
from typing import Any

API = f"http://localhost:{os.environ.get('API_PORT', '8000')}/api"


def request(method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        API + path,
        data=data,
        method=method,
        headers={"content-type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as response:
        result: dict[str, Any] = json.loads(response.read())
    return result


def main() -> None:
    health = request("GET", "/health")
    if health.get("status") != "ok":
        raise SystemExit(f"API нездоров: {health}")

    spec = {
        "kind": "arithmetic.sum_squares",
        "payload": {"start": 0, "end": 2_000, "modulus": 1_000_000_007},
        "chunk_points": 1_000,
    }
    created = request("POST", "/tasks", spec)["task"]
    task_id = created["id"]

    deadline = time.monotonic() + 60
    task: dict[str, Any] = created
    while time.monotonic() < deadline:
        task = request("GET", f"/tasks/{task_id}")["task"]
        if task["status"] == "completed":
            break
        if task["status"] in {"failed", "canceled"}:
            raise SystemExit(f"задача завершилась статусом {task['status']}: {task.get('error')}")
        time.sleep(0.5)
    else:
        raise SystemExit("задача не завершилась за 60 секунд")

    expected = sum((value * value) % 1_000_000_007 for value in range(2_001))
    result_row = task.get("result_row") or {}
    if result_row.get("metric") != expected:
        raise SystemExit(f"неверный итог: {result_row}, ожидалось {expected}")
    print(f"smoke ok: task {task_id} completed, metric={expected}")

    batch = request(
        "POST",
        "/benchmarks",
        {
            "kind": "arithmetic.sum_squares",
            "tasks": 2,
            "payload": {"start": 0, "end": 100, "modulus": 1_000_000_007},
            "chunk_points": 1_000,
            "label": "bench-smoke",
        },
    )
    benchmarks = request("GET", "/benchmarks")
    matching = [item for item in benchmarks["items"] if item["batch_id"] == batch["batch_id"]]
    if len(matching) != 1:
        raise SystemExit(f"benchmark listing missing batch {batch['batch_id']}: {benchmarks}")
    print(f"benchmark smoke ok: batch {batch['batch_id']} wall_seconds={matching[0]['wall_seconds']}")


if __name__ == "__main__":
    main()
