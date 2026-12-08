"""The Hadoop node's own sender (infra/hadoop/sender) against this server's receiver, over a real port.

Uses the Hadoop 3.4 logs the node captured in its fault demo: a worker paused for 130 s mid-task.
"""
import importlib.util
import shutil
import socket
from pathlib import Path

import pytest

from app.config import get_settings
from app.live import server as live_server
from app.live.watcher import triggers
from app.utils.parsers import parse_files

NODE = Path(__file__).resolve().parents[1] / "infra" / "hadoop"
SAMPLE = NODE / "samples" / "fault" / "application_1796731000531_0001"


def node_sender():
    spec = importlib.util.spec_from_file_location("node_sender", NODE / "sender" / "sender.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def receiver(data_dir, monkeypatch):
    """This server's live listener on a free port; yields the port."""
    port = free_port()
    monkeypatch.setenv("LIVE_LISTEN", f"127.0.0.1:{port}")
    stop = live_server.start(get_settings())
    assert live_server.listening
    yield port
    stop()


def test_the_node_sender_delivers_a_hadoop_job_that_the_check_flags(receiver, tmp_path):
    port = receiver
    module = node_sender()
    sender = module.Sender(f"http://127.0.0.1:{port}", "test-token", tmp_path / "positions.json")
    userlogs = tmp_path / "userlogs"
    samples = sorted(SAMPLE.glob("*.log"))

    def syslog(sample: Path) -> Path:
        return userlogs / SAMPLE.name / sample.stem / "syslog"

    def drain():
        for _ in range(20):
            before = dict(sender.positions)
            for path in module.syslogs([userlogs]):
                sender.forward(path)
            if sender.positions == before:
                return

    # The job is still running: half of each log so far, the last line not yet finished.
    for sample in samples:
        syslog(sample).parent.mkdir(parents=True)
        data = sample.read_bytes()
        syslog(sample).write_bytes(data[: len(data) // 2])
    drain()
    lost = dict(sender.positions)

    for sample in samples:
        syslog(sample).write_bytes(sample.read_bytes())
    drain()

    # The answers to the second half were lost: the node resends lines the laptop already stored, which must be
    # confirmed (the sender checks that), not stored twice.
    sender.positions = lost
    drain()
    assert sender.positions != lost

    live = get_settings().live_dir / SAMPLE.name
    for sample in samples:
        assert (live / sample.name).read_bytes() == sample.read_bytes()

    found = triggers(parse_files(sorted(live.glob("*.log"))), get_settings())
    assert [t["kind"] for t in found] == ["silent_task"]
    assert "silent for 131 s on NM1" in found[0]["detail"]


def test_the_node_sender_waits_out_an_outage(receiver, tmp_path, monkeypatch):
    port = receiver
    module = node_sender()
    sender = module.Sender(f"http://127.0.0.1:{free_port()}", "test-token", tmp_path / "positions.json")
    sample = sorted(SAMPLE.glob("*.log"))[0]
    syslog = tmp_path / "userlogs" / SAMPLE.name / sample.stem / "syslog"
    syslog.parent.mkdir(parents=True)
    shutil.copy(sample, syslog)

    with pytest.raises(ConnectionError):  # nothing listens there: the laptop is off
        sender.forward(syslog)
    assert sender.positions == {}

    sender.url = sender.url._replace(netloc=f"127.0.0.1:{port}")  # back on the network
    while True:
        before = dict(sender.positions)
        sender.forward(syslog)
        if sender.positions == before:
            break
    assert (get_settings().live_dir / SAMPLE.name / sample.name).read_bytes() == sample.read_bytes()


def test_the_node_sender_stops_on_a_wrong_token(receiver, tmp_path):
    port = receiver
    module = node_sender()
    sender = module.Sender(f"http://127.0.0.1:{port}", "wrong", tmp_path / "positions.json")
    sample = sorted(SAMPLE.glob("*.log"))[0]
    syslog = tmp_path / "userlogs" / SAMPLE.name / sample.stem / "syslog"
    syslog.parent.mkdir(parents=True)
    shutil.copy(sample, syslog)
    with pytest.raises(ValueError, match="HTTP 401"):
        sender.forward(syslog)
    assert not (get_settings().live_dir / SAMPLE.name).exists()
