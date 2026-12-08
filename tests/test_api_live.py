"""Live ingest: lines from a Hadoop node are stored once each, in order, and only with the right token."""
import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.live.ingest import create_live_app
from scripts.live_replay import replay

APP = "application_1700000000000_0001"
CONTAINER = "container_1700000000000_0001_01_000001"
AUTH = {"Authorization": "Bearer test-token"}


@pytest.fixture
def node(data_dir):
    with TestClient(create_live_app()) as client:
        def send(first_line, lines, container=CONTAINER, application=APP, headers=AUTH):
            return client.post("/api/live/ingest", headers=headers, json={
                "application_id": application, "container_id": container, "first_line": first_line, "lines": lines})
        yield send


def stored(container=CONTAINER) -> str:
    return (get_settings().live_dir / APP / f"{container}.log").read_text()


def test_lines_are_stored_in_order_and_a_resend_is_not_duplicated(node):
    assert node(0, ["a", "b"]).json() == {"received": 2, "next_line": 2}
    assert node(1, ["b", "c"]).json() == {"received": 2, "next_line": 3}  # the answer to the first was lost
    assert node(0, ["a"]).json() == {"received": 1, "next_line": 1}  # confirmed, not stored again
    assert stored() == "a\nb\nc\n"


def test_a_gap_is_refused_with_the_line_needed(node):
    node(0, ["a"])
    response = node(5, ["f"])
    assert response.status_code == 409 and response.json()["detail"]["next_line"] == 1
    assert stored() == "a\n"


def test_the_token_is_required(node, monkeypatch):
    assert node(0, ["a"], headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert node(0, ["a"], headers={}).status_code == 401
    monkeypatch.setenv("LIVE_TOKEN", "")
    assert node(0, ["a"]).status_code == 503
    assert not (get_settings().live_dir / APP).exists()


@pytest.mark.parametrize("change", [
    {"container": "container_1700000000000_0002_01_000001"},  # another application's container
    {"container": "../../etc/passwd"},
    {"application": "application_1/../x"},
    {"lines": ["two\nlines"]},
    {"lines": ["x"] * 501},
    {"lines": ["x" * 40_000]},
])
def test_bad_batches_are_refused(node, change):
    response = node(0, change.get("lines", ["a"]), change.get("container", CONTAINER), change.get("application", APP))
    assert response.status_code == 422
    assert not (get_settings().live_dir / APP).exists()


def test_epoch_container_ids_are_accepted(node):
    assert node(0, ["a"], container="container_e02_1700000000000_0001_01_000002").status_code == 200


def test_a_replayed_application_arrives_identical(data_dir):
    folder = data_dir / "raw" / "Hadoop" / "application_1445182159119_0004"
    with TestClient(create_live_app()) as client:
        def send(payload):
            response = client.post("/api/live/ingest", headers=AUTH, json=payload)
            return response.status_code, response.json()
        replay(folder, send, speed=1e9, sleep=lambda _: None, say=lambda _: None)
    for original in folder.glob("*.log"):
        copy = get_settings().live_dir / folder.name / original.name
        assert copy.read_text() == original.read_text()


# ------------------------------------------------------------------ watcher and alerts

import asyncio  # noqa: E402
import shutil  # noqa: E402
import time as clock  # noqa: E402

from app.live.watcher import Watcher, triggers  # noqa: E402
from app.main import create_app  # noqa: E402
from app.utils.parsers import parse_files  # noqa: E402
from tests.conftest import FAULTY, HEALTHY  # noqa: E402


def received(data_dir, application: str) -> None:
    """As if a node had sent this dataset application."""
    shutil.copytree(data_dir / "raw" / "Hadoop" / application, get_settings().live_dir / application)


def test_the_check_finds_a_fault_and_nothing_in_a_healthy_job(data_dir):
    settings = get_settings()
    faulty = triggers(parse_files(sorted((data_dir / "raw" / "Hadoop" / FAULTY).glob("*.log"))), settings)
    assert {t["kind"] for t in faulty} >= {"fault_signature"}
    assert any(t["detail"] == "disk full on MSRA-SA-41" for t in faulty)
    assert all(t["event_line"].startswith("2015-") for t in faulty)
    assert triggers(parse_files(sorted((data_dir / "raw" / "Hadoop" / HEALTHY).glob("*.log"))), settings) == []


def test_an_alert_starts_one_analysis_and_is_not_repeated(data_dir):
    launched = []

    async def launch(application):
        launched.append(application)
        return f"run-{len(launched)}"

    async def scenario():
        watcher = Watcher(get_settings(), launch, check_seconds=1, cooldown_seconds=3600)
        received(data_dir, FAULTY)
        received(data_dir, HEALTHY)
        await watcher.check()
        await watcher.check()  # nothing new
        return watcher

    watcher = asyncio.run(scenario())
    assert launched == [FAULTY]
    assert [a["run_id"] for a in watcher.alerts] == ["run-1"]
    assert {a["application_id"]: a["alerts"] for a in watcher.applications()} == {FAULTY: 1, HEALTHY: 0}


def test_something_new_waits_for_the_cooldown(data_dir):
    launched = []

    async def launch(application):
        launched.append(application)
        return "run"

    async def scenario():
        watcher = Watcher(get_settings(), launch, check_seconds=1, cooldown_seconds=3600)
        received(data_dir, FAULTY)
        await watcher.check()
        log = next((get_settings().live_dir / FAULTY).glob("*.log"))
        with log.open("a") as handle:  # the same node now reports a lost node
            handle.write("2015-10-17 15:06:00,000 ERROR [main] org.apache.hadoop.yarn.X: Node lost: MSRA-SA-41\n")
        await watcher.check()
        assert len(launched) == 1 and len(watcher.jobs[FAULTY].pending) == 1  # held back
        watcher.cooldown_seconds = 0
        await watcher.check()
        return watcher

    watcher = asyncio.run(scenario())
    assert len(launched) == 2 and watcher.alerts[0]["triggers"][0]["kind"] == "fault_signature"


def test_an_alert_is_updated_while_its_job_keeps_logging(data_dir):
    launched = []

    async def launch(application):
        launched.append(application)
        return f"run-{len(launched)}"

    async def scenario():
        watcher = Watcher(get_settings(), launch, check_seconds=1, cooldown_seconds=0)
        received(data_dir, FAULTY)
        await watcher.check()
        await watcher.check()  # nothing arrived: not analysed again
        log = next((get_settings().live_dir / FAULTY).glob("*.log"))
        with log.open("a") as handle:
            handle.write("2015-10-17 15:06:00,000 INFO [main] org.apache.hadoop.mapred.Task: Task done\n")
        await watcher.check()
        return watcher

    watcher = asyncio.run(scenario())
    assert len(launched) == 2 and len(watcher.alerts) == 1
    assert watcher.alerts[0]["run_id"] == "run-2" and watcher.applications()[0]["alerts"] == 1


def test_a_received_job_is_analysed_and_alerted(data_dir, monkeypatch):
    monkeypatch.setenv("LIVE_LISTEN", "127.0.0.1:0")  # any free port; the listener itself is tested above
    monkeypatch.setenv("LIVE_CHECK_SECONDS", "1")
    monkeypatch.setenv("LLM_MODE", "template_only")
    received(data_dir, FAULTY)
    with TestClient(create_app()) as client:
        deadline = clock.monotonic() + 60
        while clock.monotonic() < deadline:
            status = client.get("/api/live/status").json()
            if status["alerts"] and status["alerts"][0]["state"] != "analysing":
                break
            clock.sleep(0.2)
        assert status["enabled"] and status["applications"][0]["application_id"] == FAULTY
        alert = status["alerts"][0]
        assert alert["state"] == "completed" and alert["health"] == "critical"
        result = client.get(f"/api/results/{alert['run_id']}").json()
        assert result["scenario_id"] == "live" and result["application_id"] == FAULTY
        chat = client.post("/api/chat", json={"run_id": alert["run_id"], "message": "What is wrong?"})
        assert chat.status_code == 200


def test_live_is_off_without_a_listener(data_dir):
    with TestClient(create_app()) as client:
        assert client.get("/api/live/status").json()["enabled"] is False
        bad = client.post("/api/run", json={"scenario_id": "live", "application_id": "../../etc"})
        assert bad.status_code == 400


def test_detection_can_be_paused_without_losing_logs(data_dir, monkeypatch):
    monkeypatch.setenv("LIVE_LISTEN", "127.0.0.1:0")
    monkeypatch.setenv("LIVE_CHECK_SECONDS", "3600")  # only the switch wakes the check
    monkeypatch.setenv("LLM_MODE", "template_only")
    with TestClient(create_app()) as client:
        paused = client.post("/api/live/detection", json={"enabled": False}).json()
        assert paused["detecting"] is False
        received(data_dir, FAULTY)  # arrives while detection is off
        clock.sleep(0.5)
        assert client.get("/api/live/status").json()["alerts"] == []
        assert client.post("/api/live/detection", json={"enabled": True}).json()["detecting"] is True
        deadline = clock.monotonic() + 30
        while clock.monotonic() < deadline and not client.get("/api/live/status").json()["alerts"]:
            clock.sleep(0.2)
        assert client.get("/api/live/status").json()["alerts"][0]["application_id"] == FAULTY


def test_detection_cannot_be_switched_when_live_is_off(data_dir):
    with TestClient(create_app()) as client:
        assert client.post("/api/live/detection", json={"enabled": False}).status_code == 409
        assert client.get("/api/live/status").json()["detecting"] is False
