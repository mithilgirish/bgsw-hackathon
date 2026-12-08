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
    assert node(1, ["b", "c"]).json() == {"received": 1, "next_line": 3}  # the answer to the first was lost
    assert node(0, ["a"]).json() == {"received": 0, "next_line": 3}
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
