import time

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app, cache, runs
from app.orchestrator import scenarios
from tests.helpers import AM, line, silent_task_log, write_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "data_dir", tmp_path / "raw")
    monkeypatch.setattr(settings, "artifacts_dir", tmp_path / "artifacts")
    monkeypatch.setattr(settings, "processed_dir", tmp_path / "processed")
    log = silent_task_log() + [line(210, "ERROR", "rm.RMContainerAllocator", "boom")]
    write_app(settings.data_dir, {AM: log}, app=scenarios()["machine_down"].application_id)
    runs.clear()
    cache.clear()
    with TestClient(app) as client:
        yield client


def run_to_completion(client, **body):
    response = client.post("/api/run", json={"scenario_id": "machine_down", **body})
    assert response.status_code == 202
    run_id = response.json()["run_id"]
    for _ in range(100):
        result = client.get(f"/api/results/{run_id}")
        if result.status_code != 409:
            return response.json(), result.json()
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_silent_task_is_found_before_the_error(client):
    _, result = run_to_completion(client)

    assert result["summary"]["highest_risk"] == "High"
    assert result["anomalies"][0]["kind"] == "silent_task"
    assert "before the first ERROR line" in result["findings"]["early_signals"][0]
    assert {s["name"]: s["source"] for s in result["metrics_series"]}["cpu_utilisation"] == (
        "unavailable"
    )


def test_parallel_and_sequential_agree_and_cache_hits(client):
    first, parallel = run_to_completion(client)
    _, sequential = run_to_completion(client, execution_mode="sequential")
    for key in ("anomalies", "incidents", "findings", "metrics_series", "timeline"):
        assert parallel[key] == sequential[key]

    again, _ = run_to_completion(client)
    assert again == {"run_id": first["run_id"], "cached": True}


def test_status_stream_and_errors(client):
    started, _ = run_to_completion(client)
    stream = client.get(
        f"/status/{started['run_id']}", headers={"accept": "text/event-stream"}
    ).text
    assert '"agent":"pipeline"' in stream and '"agent":"anomaly"' in stream

    assert client.get("/api/results/nope").json()["error"]["code"] == "http_404"
    bad = client.post("/api/run", json={"scenario_id": "../etc"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "invalid_request"
