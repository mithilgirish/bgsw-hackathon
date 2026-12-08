"""Forward newline-terminated UTF-8 Hadoop syslog records."""

import argparse
import hashlib
import http.client
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit


def syslogs(roots):
    for root in roots:
        yield from sorted(root.glob("application_*/container_*/syslog"))


class Sender:
    def __init__(self, url, token, state_file):
        self.url = urlsplit(url.rstrip("/") + "/api/live/ingest")
        if self.url.scheme not in {"http", "https"} or not self.url.hostname:
            raise ValueError("LOGPULSE_URL must be an HTTP(S) base URL")
        if self.url.username or self.url.query or self.url.fragment:
            raise ValueError("LOGPULSE_URL must omit credentials, queries and fragments")
        self.token = token
        self.state_file = state_file
        try:
            self.positions = json.loads(state_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.positions = {}

    def send(self, application, container, first, lines):
        body = json.dumps({
            "application_id": application,
            "container_id": container,
            "first_line": first,
            "lines": lines,
        }).encode("utf-8")
        connection = (http.client.HTTPSConnection if self.url.scheme == "https"
                      else http.client.HTTPConnection)
        client = connection(self.url.hostname, self.url.port, timeout=2)
        try:
            client.request("POST", self.url.path, body, {
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            })
            response = client.getresponse()
            if response.status != 200:
                raise ValueError(f"ingest returned HTTP {response.status}")
            ack = json.loads(response.read(8192))
            if (not isinstance(ack, dict) or ack.get("next_line") != first + len(lines)
                    or ack.get("received") != len(lines)):
                raise ValueError("invalid ingest acknowledgement")
        finally:
            client.close()

    def forward(self, path):
        application, container = path.parent.parent.name, path.parent.name
        key = f"{application}/{container}"
        first, offset, old_inode = self.positions.get(key, (0, 0, None))
        with path.open("rb") as source:
            info = os.fstat(source.fileno())
            if old_inode is not None and (old_inode != info.st_ino or offset > info.st_size):
                raise ValueError("syslog was replaced or truncated; explicit recovery is required")
            source.seek(offset)
            lines = []
            next_offset = offset
            for _ in range(500):
                line = source.readline()
                if not line.endswith(b"\n"):
                    break
                lines.append(line[:-1].decode("utf-8"))
                next_offset = source.tell()
        if not lines:
            return
        self.send(application, container, first, lines)
        updated = {**self.positions, key: [first + len(lines), next_offset, info.st_ino]}
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        temp = self.state_file.with_suffix(".json.tmp")
        with temp.open("w", encoding="utf-8") as file:
            json.dump(updated, file)
            file.flush()
            os.fsync(file.fileno())
        temp.replace(self.state_file)
        self.positions = updated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", type=Path, nargs="+")
    args = parser.parse_args()
    token = os.environ.get("LOGPULSE_TOKEN")
    if not token:
        parser.error("LOGPULSE_TOKEN is required")
    url = os.environ["LOGPULSE_URL"].rstrip("/")
    destination = hashlib.sha256(url.encode()).hexdigest()[:16]
    state = Path(os.environ.get("LOGPULSE_STATE_DIR", "."))
    sender = Sender(url, token, state / f"positions-{destination}.json")
    while True:
        due = time.monotonic() + 1
        for path in syslogs(args.roots):
            try:
                sender.forward(path)
            except (OSError, ValueError, http.client.HTTPException) as error:
                print(f"{path}: {error}", file=sys.stderr)
                # A failed receiver can affect every stream. Retry next scan without a timeout per file.
                if isinstance(error, (ConnectionError, TimeoutError, http.client.HTTPException)):
                    break
        time.sleep(max(0, due - time.monotonic()))


if __name__ == "__main__":
    main()
