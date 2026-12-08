"""Saved analyses: reuse, grounding, search, vectors, and what survives a restart."""
import asyncio
import sqlite3
import time

import pytest
from conftest import FAULTY
from fastapi.testclient import TestClient

from app import main, orchestrator
from app.agents import ingestion
from app.config import get_settings
from app.llm import client as llm
from app.main import create_app
from app.store import Store


def wait(client, run_id):
    for _ in range(200):
        status = client.get(f"/api/status/{run_id}").json()
        if status["state"] != "running":
            return status
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def analyse(client, **request):
    started = client.post("/api/run", json={"scenario_id": "disk_full", **request}).json()
    assert wait(client, started["run_id"])["state"] == "completed"
    return started


def rows(data_dir, sql, *args):
    db = sqlite3.connect(data_dir / "db" / "logpulse.db")
    try:
        with db:
            return db.execute(sql, args).fetchall()
    finally:
        db.close()


def result_of(client, run_id):
    response = client.get(f"/api/results/{run_id}")
    assert response.status_code == 200, response.text
    return response.json()


def test_an_analysis_is_computed_once_and_survives_a_restart(data_dir, monkeypatch):
    with TestClient(create_app()) as client:
        first = analyse(client)
        before = result_of(client, first["run_id"])
    main.RUNS.clear()  # a restarted server remembers nothing in memory

    def no_work(*_):
        raise AssertionError("a saved analysis must not be computed again")

    monkeypatch.setattr(ingestion, "run", no_work)
    with TestClient(create_app()) as client:
        again = client.post("/api/run", json={"scenario_id": "disk_full"}).json()
        assert again == {"run_id": first["run_id"], "state": "completed", "cached": True}
        assert result_of(client, first["run_id"]) == before
        status = client.get(f"/api/status/{first['run_id']}").json()
        assert status["state"] == "completed" and {e["agent"] for e in status["events"]} == set(orchestrator.AGENTS)
    assert rows(data_dir, "SELECT count(*) FROM runs") == [(1,)]


def test_run_analysis_again_and_changed_logs_compute_afresh(data_dir):
    with TestClient(create_app()) as client:
        first = analyse(client)
        forced = analyse(client, use_cache=False)
        assert forced["run_id"] != first["run_id"]
        assert client.post("/api/run", json={"scenario_id": "disk_full"}).json()["run_id"] == forced["run_id"]
        assert rows(data_dir, "SELECT count(*) FROM log_sets") == [(1,)]  # the same lines are stored once

        log = next((data_dir / "raw" / "Hadoop" / FAULTY).glob("*.log"))
        log.write_text(log.read_text() + "2015-10-17 15:05:00,000 WARN [main] a.B: slow\n")
        changed = analyse(client)
        assert changed["cached"] is False and changed["run_id"] != forced["run_id"]


def test_agent_data_grounding_and_search(data_dir):
    with TestClient(create_app()) as client:
        run_id = analyse(client)["run_id"]
        result = result_of(client, run_id)
    store = orchestrator.store_for(get_settings())

    outputs = store.agent_outputs(run_id)
    assert set(outputs) == set(orchestrator.AGENTS) and all(o["status"] == "completed" for o in outputs.values())
    assert outputs["ingestion"]["output"]["ingestion"]["total_events"] == result["summary"]["total_events"]
    assert rows(data_dir, "SELECT count(*) FROM events") == [(result["summary"]["total_events"],)]

    prediction = result["predictions"][0]
    lines = store.evidence_for(run_id, "prediction", prediction["id"])
    assert [line["event_id"] for line in lines][: len(prediction["evidence"])] == prediction["evidence"]
    first = lines[0]
    assert first["raw_line"] == result["evidence_events"][first["event_id"]]["raw_line"]
    assert first["ts"] == result["evidence_events"][first["event_id"]]["timestamp"]

    found = store.search_events(run_id, "enough space")
    assert found and all("space" in f"{hit['message']} {hit['stack_trace']}" for hit in found)
    assert store.search_events(run_id, '") OR NEAR( *') == []  # plain words only, never query syntax
    assert store.search_events("f" * 32, "space") == []


def test_unchanged_results_are_not_downloaded_again(data_dir):
    with TestClient(create_app()) as client:
        run_id = analyse(client)["run_id"]
        tag = client.get(f"/api/results/{run_id}").headers["etag"]
        unchanged = client.get(f"/api/results/{run_id}", headers={"If-None-Match": tag})
        assert unchanged.status_code == 304 and unchanged.content == b""
        assert client.get(f"/api/results/{run_id}", headers={"If-None-Match": f"W/{tag}"}).status_code == 304

        client.post("/api/recommendations/R1/decision", json={"run_id": run_id, "decision": "dismissed"})
        client.post("/api/recommendations/R1/decision", json={"run_id": run_id, "decision": "approved"})
        changed = client.get(f"/api/results/{run_id}", headers={"If-None-Match": tag})
        assert changed.status_code == 200 and changed.json()["recommendations"][0]["decision"] == "approved"
        client.post("/api/chat", json={"run_id": run_id, "message": "Why?"})
    assert rows(data_dir, "SELECT decision FROM decisions ORDER BY id") == [("dismissed",), ("approved",)]
    assert rows(data_dir, "SELECT question FROM chat_turns") == [("Why?",)]


def test_only_the_explanation_is_retried_when_the_language_model_failed(data_dir, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    reply = llm.Reply(None, error="openai: APITimeoutError")

    async def answer(*_):
        return reply

    monkeypatch.setattr(llm, "complete_json", answer)
    with TestClient(create_app()) as client:
        first = analyse(client)
        before = result_of(client, first["run_id"])
        assert before["advisor_summary"]["provider_used"] == "template"
        assert client.post("/api/run", json={"scenario_id": "disk_full"}).json()["run_id"] == first["run_id"]

        def long_ago():
            rows(data_dir, "UPDATE runs SET explanation_tried_at = 0")

        monkeypatch.setattr(ingestion, "run", lambda *_: pytest.fail("only the Advisor may run again"))
        long_ago()
        still_down = analyse(client)  # asked again, still failing: the saved analysis is served
        assert result_of(client, still_down["run_id"])["run_id"] == first["run_id"]

        reply = llm.Reply({"summary": "The disk filled up.", "recommendations": []}, "openai", False)
        long_ago()
        better = analyse(client)
        after = result_of(client, better["run_id"])
        assert after["run_id"] != first["run_id"]
        assert after["advisor_summary"] == {"text": "The disk filled up.", "provider_used": "openai",
                                            "fallback_used": False}
        assert after["anomalies"] == before["anomalies"] and after["predictions"] == before["predictions"]
        assert not [e for e in after["errors"] if e.startswith("advisor:")]
        assert client.post("/api/run", json={"scenario_id": "disk_full"}).json()["run_id"] == after["run_id"]
    assert set(orchestrator.store_for(get_settings()).agent_outputs(after["run_id"])) == set(orchestrator.AGENTS)


def test_a_run_with_a_failed_agent_is_never_reused(data_dir, monkeypatch):
    from app.agents import correlation

    monkeypatch.setattr(correlation, "run", lambda *_: 1 / 0)
    with TestClient(create_app()) as client:
        first = analyse(client)
        assert result_of(client, first["run_id"])["errors"]
        assert analyse(client)["run_id"] != first["run_id"]


def test_the_same_request_twice_at_once_runs_once(data_dir, monkeypatch):
    real = orchestrator.run_pipeline

    async def slow(*args):
        await asyncio.sleep(0.5)
        return await real(*args)

    monkeypatch.setattr(orchestrator, "run_pipeline", slow)
    with TestClient(create_app()) as client:
        first = client.post("/api/run", json={"scenario_id": "disk_full"}).json()
        second = client.post("/api/run", json={"scenario_id": "disk_full"}).json()
        assert second["run_id"] == first["run_id"] and second["state"] == "running"
        assert wait(client, first["run_id"])["state"] == "completed"


def test_a_run_cut_off_by_a_restart_is_reported_as_failed(data_dir):
    store = orchestrator.store_for(get_settings())
    store.start_run("a" * 32, "disk_full", "application_x", "parallel", "fingerprint", "log-set")
    with TestClient(create_app()) as client:
        assert client.get(f"/api/status/{'a' * 32}").json()["state"] == "failed"
        response = client.get(f"/api/results/{'a' * 32}")
        assert response.status_code == 500 and "stopped" in response.json()["detail"]


def test_vectors_and_pruning(data_dir):
    with TestClient(create_app()) as client:
        old = analyse(client)["run_id"]
        client.post("/api/recommendations/R1/decision", json={"run_id": old, "decision": "approved"})
        log_set = rows(data_dir, "SELECT log_set FROM runs")[0][0]
    store = orchestrator.store_for(get_settings())

    def item(ref, embedding, scope=log_set, kind="message"):
        return {"kind": kind, "scope": scope, "ref": ref, "text": f"text {ref}", "embedding": embedding}

    store.add_vectors("m", [item("a", [1, 0, 0]), item("b", [0, 1, 0]), item("c", [1, 0.1, 0], scope="dataset"),
                            item("d", [1, 0, 0], kind="finding", scope=old)])
    assert [hit["ref"] for hit in store.search_vectors("m", [1, 0, 0], k=2, kind="message")] == ["a", "c"]
    assert [hit["ref"] for hit in store.search_vectors("m", [1, 0, 0], scope="dataset")] == ["c"]
    store.add_vectors("m", [item("a", [0, 0, 1])])  # same item again: replaced, not duplicated
    assert [hit["ref"] for hit in store.search_vectors("m", [0, 0, 1], k=1)] == ["a"]
    assert rows(data_dir, "SELECT count(*) FROM vector_items") == [(4,)]
    assert store.search_vectors("another-model", [1, 0, 0]) == [] and store.search_vectors("m", [1, 0]) == []

    store.prune(keep=0)
    for table in ("runs", "agent_outputs", "findings", "evidence", "log_sets", "events"):
        assert rows(data_dir, f"SELECT count(*) FROM {table}") == [(0,)], table
    rows(data_dir, "INSERT INTO events_fts(events_fts) VALUES ('integrity-check')")  # raises if out of step
    assert rows(data_dir, "SELECT ref FROM vector_items") == [("c",)]  # not tied to a run: kept
    assert rows(data_dir, "SELECT count(*) FROM decisions") == [(1,)]  # the audit trail stays


def test_the_database_is_recreated_if_deleted(tmp_path):
    store = Store(tmp_path / "db" / "logpulse.db")
    store.mark_interrupted()
    for path in (tmp_path / "db").iterdir():
        path.unlink()
    assert store.find_reusable("anything") is None


def test_an_unexpected_error_is_answered_in_json_not_plain_text(data_dir):
    """The page tells a failing backend from a stopped one by this."""
    origin = "http://localhost:3000"
    with TestClient(create_app()) as client:
        (data_dir / "db" / "logpulse.db").write_bytes(b"damaged " * 512)
        for extra in ("-wal", "-shm"):
            (data_dir / "db" / f"logpulse.db{extra}").unlink(missing_ok=True)
        response = client.post("/api/run", json={"scenario_id": "disk_full"}, headers={"Origin": origin})
        assert response.status_code == 500
        assert response.json() == {"detail": "The backend hit an error (DatabaseError). Its log has the details."}
        assert response.headers["access-control-allow-origin"] == origin
        assert client.get("/api/health").status_code == 200

