"""Smoke test against a running ClusterFlow stack."""

import json
import os
import time
import urllib.request

BASE = os.environ.get("API_URL", "http://127.0.0.1:8080/api")


def request(path: str, data=None):
    body = None if data is None else json.dumps(data).encode()
    req = urllib.request.Request(
        BASE + path,
        data=body,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as response:
        return json.load(response)


def wait(job: int, timeout: float = 60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        detail = request(f"/jobs/{job}")
        if detail["job"]["ended"]:
            return detail
        time.sleep(0.25)
    raise TimeoutError(f"job {job} did not finish")


def main() -> None:
    assert request("/ready") >= 1, "api is not ready"
    job = request(
        "/jobs",
        {
            "kind": "pi",
            "params": {"points": 200000, "seed": 42},
            "parts": 10,
            "slots": 1,
            "priority": 1,
        },
    )
    detail = wait(job)
    assert detail["job"]["state"] == "done", detail["job"]
    result = detail["job"]["result"]
    assert result["points"] == 200000
    assert len(detail["pieces"]) == 10
    assert all(piece["output"] is not None for piece in detail["pieces"])
    assert result["hits"] == sum(piece["output"]["hits"] for piece in detail["pieces"])
    assert abs(result["pi"] - 4 * result["hits"] / result["points"]) < 1e-12
    summary = request("/summary?minutes=5")
    assert summary["total"] >= 1 and summary["capacity"] >= 1
    print("PASS: health, job completion, piece sums and summary", flush=True)


if __name__ == "__main__":
    main()
