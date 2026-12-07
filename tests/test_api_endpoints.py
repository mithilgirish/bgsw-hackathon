"""The HTTP contract the frontend relies on."""
import json
import os
import time

from fastapi.testclient import TestClient

from app.main import create_app, prune_results
from contracts import schemas


def wait(client, run_id):
    for _ in range(200):
        status = client.get(f"/api/status/{run_id}").json()
        if status["state"] != "running":
            return status
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_full_flow(data_dir):
    with TestClient(create_app()) as client:
        assert client.get("/health").json()["data_available"] is True
        assert {s["id"] for s in client.get("/api/scenarios").json()} == {"disk_full", "normal"}

        run_id = client.post("/api/run", json={"scenario_id": "disk_full"}).json()["run_id"]
        assert wait(client, run_id)["state"] == "completed"
        schemas.StatusResponse.model_validate(client.get(f"/status/{run_id}").json())
        stream = client.get(f"/api/status/{run_id}?stream=true").text
        assert "event: agent" in stream and "event: done" in stream

        result = schemas.ResultPayload.model_validate(client.get(f"/api/results/{run_id}").json())
        assert result.recommendations and client.get("/results").json()["run_id"] == run_id

        chat = client.post("/api/chat", json={"run_id": run_id, "message": "Why is CPU high?"}).json()
        schemas.ChatResponse.model_validate(chat)
        assert "no CPU" in chat["answer"] and chat["citations"] and chat["fallback_used"]

        decision = {"run_id": run_id, "decision": "approved"}
        assert client.post("/api/recommendations/R1/decision", json=decision).status_code == 200
        assert client.get(f"/api/results/{run_id}").json()["recommendations"][0]["decision"] == "approved"

        again = client.post("/api/run", json={"scenario_id": "disk_full"}).json()
        assert again["cached"] is True


def test_bad_requests(data_dir):
    with TestClient(create_app()) as client:
        assert client.post("/api/run", json={"scenario_id": "nope"}).status_code == 422
        assert client.post("/api/run", json={"scenario_id": "machine_down"}).status_code == 400
        assert client.get("/api/results/..%2F..%2Fsecret").status_code == 404
        assert client.get("/api/results/" + "f" * 32).status_code == 404
        assert client.get("/api/evaluation").status_code == 404


def test_old_result_files_are_removed(tmp_path):
    for age, run_id in enumerate(("a" * 32, "b" * 32, "c" * 32)):
        for name in (f"run-{run_id}.json", f"chat-{run_id}.json", f"decisions-{run_id}.json"):
            (tmp_path / name).write_text("{}")
            os.utime(tmp_path / name, (1000 + age, 1000 + age))
    (tmp_path / "input-kept.json").write_text("{}")
    prune_results(tmp_path, keep=1)
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        ["input-kept.json", f"run-{'c' * 32}.json", f"chat-{'c' * 32}.json", f"decisions-{'c' * 32}.json"])


def test_progress_stream_cannot_be_held_back_by_a_proxy(data_dir):
    with TestClient(create_app()) as client:
        run_id = client.post("/api/run", json={"scenario_id": "disk_full"}).json()["run_id"]
        wait(client, run_id)
        headers = client.get(f"/api/status/{run_id}?stream=true").headers
        assert "no-transform" in headers["cache-control"]


def test_progress_reports_real_steps_and_figures(data_dir):
    with TestClient(create_app()) as client:
        run_id = client.post("/api/run", json={"scenario_id": "disk_full", "use_cache": False}).json()["run_id"]
        wait(client, run_id)
        stream = client.get(f"/api/status/{run_id}?stream=true").text
        summary = client.get(f"/api/results/{run_id}").json()["summary"]
    events = [json.loads(line[len("data: "):]) for block in stream.split("\n\n") if block.startswith("event: agent")
              for line in block.splitlines() if line.startswith("data: ")]
    # the stream sends events as stored, so each one must already carry every contract field
    assert all(set(event) == set(schemas.StatusEvent.model_fields) for event in events)
    steps = {(event["agent"], event["step"]) for event in events if event["state"] == "running"}
    assert {("ingestion", "Reading log files"), ("correlation", "Linking event groups"),
            ("prediction", "Assessing targets")} <= steps
    done = {event["agent"]: event["facts"] for event in events if event["state"] == "completed"}
    assert done["ingestion"]["Log events"] == summary["total_events"]
    assert done["ingestion"]["Errors"] == summary["error_count"]
    assert done["anomaly"]["Anomalous windows"] == summary["anomaly_count"]

