"""Local test double for LogPulse's live ingest endpoint."""

import argparse
import hmac
import json
import os
import re
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

APPLICATION = re.compile(r"application_(\d+_\d+)")
CONTAINER = re.compile(r"container_(?:e\d+_)?(\d+_\d+)_\d+_\d+")
MAX_BODY = 16 * 1024 * 1024


def persist(output, batch):
    if not isinstance(batch, dict):
        raise ValueError("JSON object required")
    application = APPLICATION.fullmatch(batch.get("application_id", ""))
    container = CONTAINER.fullmatch(batch.get("container_id", ""))
    if not application or not container or application[1] != container[1]:
        raise ValueError("invalid application or container ID")
    first, lines = batch.get("first_line"), batch.get("lines")
    if (type(first) is not int or first < 0 or not isinstance(lines, list)
            or not 1 <= len(lines) <= 500
            or any(not isinstance(line, str) or "\n" in line for line in lines)):
        raise ValueError("invalid line range")
    path = output / application[0] / (container[0] + ".log")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        previous = path.read_bytes()
    except FileNotFoundError:
        previous = b""
    stored = previous.split(b"\n")[:-1]
    batch_bytes = [line.encode("utf-8") for line in lines]
    end = first + len(lines)
    overlap = min(end, len(stored)) - first
    if overlap < 0 or stored[first:first + overlap] != batch_bytes[:overlap]:
        return 409, {"next_line": len(stored)}
    if overlap < len(lines):
        temporary = path.with_suffix(".tmp")
        with temporary.open("wb") as file:
            file.write(previous)
            file.writelines(line + b"\n" for line in batch_bytes[overlap:])
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    return 200, {"received": len(lines), "next_line": end}


def server(bind, port, output, token):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(5)
            super().setup()

        def reply(self, code, payload):
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if self.path != "/api/live/ingest":
                self.reply(404, {"error": "unknown endpoint"})
                return
            actual = self.headers.get("Authorization", "").encode()
            if not hmac.compare_digest(actual, f"Bearer {token}".encode()):
                self.reply(401, {"error": "unauthorized"})
                return
            if self.headers.get_content_type() != "application/json":
                self.reply(415, {"error": "application/json required"})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= MAX_BODY:
                    raise ValueError("invalid body size")
                code, reply = persist(output, json.loads(self.rfile.read(size)))
            except (TypeError, ValueError) as error:
                code, reply = 400, {"error": str(error)}
            except OSError:
                code, reply = 503, {"error": "write unavailable"}
            self.reply(code, reply)

    return HTTPServer((bind, port), Handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="localhost")
    parser.add_argument("--port", type=int, default=8091)
    parser.add_argument("--output", default=Path("received"), type=Path)
    args = parser.parse_args()
    token = os.environ.get("LOGPULSE_TOKEN")
    if not token:
        parser.error("LOGPULSE_TOKEN is required")
    with server(args.bind, args.port, args.output, token) as receiver:
        receiver.serve_forever()


if __name__ == "__main__":
    main()
