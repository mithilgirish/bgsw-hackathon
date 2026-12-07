"""The HTTP contract the frontend relies on."""
import time

from fastapi.testclient import TestClient

from app.main import create_app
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
