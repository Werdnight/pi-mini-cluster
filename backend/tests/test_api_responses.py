"""Contract tests for JSON API response models and OpenAPI declarations."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime
from uuid import uuid4

from app.api.app import create_app
from app.api.schemas import (
    BenchmarkCreateResponse,
    CancelTaskResponse,
    HandlerDescription,
    HealthResponse,
    MetricsResponse,
    SQLReport,
    TaskDetailResponse,
    TaskListResponse,
    TaskPartResponse,
)


class ResponseSchemaTests(unittest.TestCase):
    def test_task_detail_keeps_nested_parts_and_nullable_result(self) -> None:
        task_id = uuid4()
        response = TaskDetailResponse.model_validate(
            {
                "task": {
                    "id": task_id,
                    "kind": "monte_carlo.pi",
                    "title": "Pi",
                    "payload": {},
                    "status": "completed",
                    "priority": 0,
                    "cpu_slots": 1,
                    "attempt_limit": 3,
                    "part_count": 1,
                    "chunk_points": 1000,
                    "split_seed": None,
                    "total_hits": 0,
                    "total_points": 1000,
                    "result": {"value": 3.14},
                    "cancel_requested_at": None,
                    "updated_at": datetime.now(UTC),
                    "result_row": None,
                    "parts": [],
                    "created_at": datetime.now(UTC),
                    "started_at": None,
                    "finished_at": None,
                    "error": None,
                    "batch_id": None,
                    "parts_done": 1,
                    "parts_running": 0,
                    "parts_total": 1,
                    "attempts_detail": [],
                }
            }
        )
        self.assertEqual(response.task.id, task_id)
        self.assertEqual(response.model_dump(mode="json")["task"]["started_at"], None)

    def test_task_list_and_detail_accept_nested_dynamic_fields(self) -> None:
        part = TaskPartResponse.model_validate(
            {
                "id": uuid4(),
                "idx": 0,
                "seed": 7,
                "points": 1000,
                "metric": None,
                "weight": None,
                "status": "queued",
                "worker_id": None,
                "attempt_id": None,
                "retries": 0,
                "cpu_slots": 1,
                "error": None,
                "started_at": None,
                "finished_at": None,
                "detail": {"sample": 1},
            }
        )
        self.assertEqual(part.detail, {"sample": 1})
        self.assertEqual(TaskListResponse(items=[], count=0).count, 0)
        detail = TaskDetailResponse(
            task={
                "id": uuid4(),
                "kind": "pi",
                "title": "Pi",
                "payload": {},
                "status": "queued",
                "priority": 0,
                "cpu_slots": 1,
                "attempt_limit": 3,
                "part_count": 1,
                "chunk_points": None,
                "split_seed": None,
                "batch_id": None,
                "total_hits": None,
                "total_points": None,
                "result": None,
                "error": None,
                "cancel_requested_at": None,
                "created_at": datetime.now(UTC),
                "started_at": None,
                "finished_at": None,
                "updated_at": datetime.now(UTC),
                "parts": [part.model_dump()],
                "attempts_detail": [],
                "result_row": None,
            }
        )
        self.assertIsNone(detail.task.result_row)

    def test_cancellation_keeps_optional_canceled_parts(self) -> None:
        response = CancelTaskResponse(id=uuid4(), status="completed", changed=False)
        self.assertNotIn("canceled_parts", response.model_dump())
        self.assertEqual(
            CancelTaskResponse(id=uuid4(), status="canceled", changed=True, canceled_parts=2).canceled_parts, 2
        )

    def test_cancel_response_serialization_omits_missing_optional_field(self) -> None:
        response = CancelTaskResponse(id=uuid4(), status="completed", changed=False)
        self.assertNotIn("canceled_parts", response.model_dump(mode="json"))

    def test_task_summary_does_not_add_alias_or_default_fields(self) -> None:
        summary = TaskListResponse(
            items=[
                {
                    "id": uuid4(),
                    "kind": "pi",
                    "title": "Pi",
                    "status": "queued",
                    "priority": 0,
                    "cpu_slots": 1,
                    "part_count": 1,
                    "chunk_points": None,
                    "created_at": datetime.now(UTC),
                    "started_at": None,
                    "finished_at": None,
                    "error": None,
                    "batch_id": None,
                    "parts_done": 0,
                    "parts_running": 0,
                    "parts_total": 1,
                    "attempts": 0,
                }
            ],
            count=1,
        )
        keys = set(summary.model_dump(mode="json")["items"][0])
        self.assertEqual(
            keys,
            {
                "id",
                "kind",
                "title",
                "status",
                "priority",
                "cpu_slots",
                "part_count",
                "chunk_points",
                "created_at",
                "started_at",
                "finished_at",
                "error",
                "batch_id",
                "parts_done",
                "parts_running",
                "parts_total",
                "attempts",
            },
        )

    def test_benchmark_and_dynamic_report_serialization(self) -> None:
        benchmark = BenchmarkCreateResponse(batch_id=uuid4(), tasks=[{"id": "task-id", "parts": 3}], label="run")
        self.assertEqual(benchmark.tasks[0].parts, 3)
        report = SQLReport(key="r", title="Report", sql="select 1", rows=[{"dynamic": 1}], row_count=1)
        self.assertEqual(report.rows, [{"dynamic": 1}])

    def test_health_handlers_and_metrics_are_typed(self) -> None:
        health = HealthResponse(status="ok", version="1", database="reachable", migrations=2, handlers=["pi"])
        handler = HandlerDescription(kind="pi", title="Pi", description="calc", schema={"properties": {}})
        metrics = MetricsResponse(
            generated_at=datetime.now(UTC),
            queue={
                "queued_tasks": 1,
                "active_tasks": 0,
                "queued_parts": 0,
                "running_parts": 0,
                "used_slots": 0,
                "cluster_slots": 2,
                "total_retries": 0,
                "total_attempts": 0,
                "broken_attempts": 0,
            },
            performance={
                "total": 2,
                "completed": 1,
                "failed": 0,
                "canceled": 0,
                "avg_duration_s": None,
                "p50_duration_s": None,
                "avg_wait_s": None,
                "error_percent": 0.0,
            },
            timing={"avg_wait_s": None, "p50_wait_s": None, "avg_duration_s": None, "max_duration_s": None},
            workers=[
                {
                    "id": "worker-1",
                    "cpu_slots": 2,
                    "status": "idle",
                    "used_slots": 0,
                    "parts_done": 0,
                    "parts_failed": 0,
                    "tasks_done": 0,
                }
            ],
        )
        self.assertEqual(health.handlers, ["pi"])
        self.assertIn("properties", handler.schema_)
        self.assertEqual(metrics.queue.queued_tasks, 1)

    def test_every_successful_json_api_route_has_response_schema(self) -> None:
        schema = create_app().openapi()
        json_paths = [
            path
            for path, methods in schema["paths"].items()
            if path.startswith("/api/") and path != "/api/metrics/prometheus"
            for operation in methods.values()
            if isinstance(operation, dict)
            and "responses" in operation
            and "application/json"
            in operation["responses"].get("200", operation["responses"].get("201", {})).get("content", {})
        ]
        self.assertGreater(len(json_paths), 0)
        for path in json_paths:
            methods = schema["paths"][path]
            operations = [value for value in methods.values() if isinstance(value, dict) and "responses" in value]
            for operation in operations:
                success = operation["responses"].get("200") or operation["responses"].get("201")
                if success and "application/json" in success.get("content", {}):
                    response_schema = success["content"]["application/json"]["schema"]
                    self.assertTrue(
                        "$ref" in response_schema or "$ref" in response_schema.get("items", {}),
                        f"{path} response should reference a Pydantic schema",
                    )


if __name__ == "__main__":
    unittest.main()
