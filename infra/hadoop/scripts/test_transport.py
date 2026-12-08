"""Exercise the fixed protocol locally without Hadoop or third-party dependencies."""

import argparse
import hashlib
import http.client
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mock_receiver import server  # noqa: E402
from sender.sender import Sender  # noqa: E402


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def start_receiver(output, port=0):
    receiver = server("localhost", port, output, "test-token")
    thread = threading.Thread(target=receiver.serve_forever)
    thread.start()
    return receiver, thread


def stop_receiver(receiver, thread):
    receiver.shutdown()
    thread.join()
    receiver.server_close()


def test_transport(work, outage_seconds):
    app, container = "application_1700000000000_0001", "container_1700000000000_0001_01_000001"
    syslog = work / "userlogs" / app / container / "syslog"
    syslog.parent.mkdir(parents=True)
    initial = b"2026-01-01 00:00:00,000 INFO [main] Test: started\n" + b"\tat Test.run(Test.java:10)  \n" * 510
    syslog.write_bytes(initial + b"partial")
    out = work / "received"
    received = out / app / (container + ".log")
    receiver, thread = start_receiver(out)
    port = receiver.server_port
    url = f"http://localhost:{port}"
    state = work / "positions.json"
    sender = Sender(url, "test-token", state)
    try:
        try:
            Sender(url, "wrong-token", work / "wrong.json").forward(syslog)
        except ValueError as error:
            check("401" in str(error), "token rejection")
        else:
            raise AssertionError("accepted wrong token")
        sender.forward(syslog)
        check(received.read_bytes().count(b"\n") == 500, "first batch limit")
        sender.forward(syslog)
        check(received.read_bytes() == initial, "partial line leaked or log bytes changed")
    finally:
        stop_receiver(receiver, thread)

    saved = state.read_bytes()
    deadline = time.monotonic() + outage_seconds
    with syslog.open("ab") as log:
        log.write(" line é\n\nsecond entry\n".encode())
    while True:
        try:
            sender.forward(syslog)
        except (OSError, http.client.HTTPException):
            check(state.read_bytes() == saved, "failure advanced sender checkpoint")
        else:
            raise AssertionError("sender reached stopped receiver")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(1, remaining))
    check(received.read_bytes() == initial, "receiver data changed during outage")

    receiver, thread = start_receiver(out, port=port)
    try:
        # Persist a batch and discard its acknowledgement, then restart at the old checkpoint.
        class LostAck(Sender):
            def send(self, *args):
                super().send(*args)
                raise ConnectionResetError("ack lost")

        try:
            LostAck(url, "test-token", state).forward(syslog)
        except ConnectionResetError:
            check(state.read_bytes() == saved, "lost ack advanced sender checkpoint")
        else:
            raise AssertionError("failed to simulate lost ack")
        restarted = Sender(url, "test-token", state)
        restarted.forward(syslog)
        restarted.forward(syslog)
        check(state.read_bytes() != saved, "restart did not advance sender checkpoint")
        source_hash = hashlib.sha256(syslog.read_bytes()).hexdigest()
        check(hashlib.sha256(received.read_bytes()).hexdigest() == source_hash,
              "source and received logs differ")
        print(f"Transport passed after {outage_seconds}s offline. SHA-256 {source_hash}")
    finally:
        stop_receiver(receiver, thread)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outage-seconds", default=30, type=int)
    args = parser.parse_args()
    ignored = ROOT / "received"
    ignored.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ignored) as path:
        test_transport(Path(path), args.outage_seconds)
