"""Inspect the Hadoop logs from the sender container."""

import argparse
import json
import os
import re
import socket
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

ROOTS = {service: Path("/") / service / "userlogs" for service in ("nm1", "nm2")}
HEADER = re.compile(
    r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}\s+"
    r"(TRACE|DEBUG|INFO|WARN|ERROR|FATAL)\s+\[.*?\]\s+[\w.$-]+:\s?.*$"
)
TIMESTAMP_START = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}")
PROGRESS = re.compile(r"Progress of TaskAttempt (attempt_\S+) is : ")
TRANSITION = re.compile(r"(attempt_\S+) TaskAttempt Transitioned from (\w+) to (\w+)")
ASSIGNMENT = re.compile(
    r"TaskAttempt: \[(attempt_\w+)\] using containerId: \[?(container_\w+) on NM: \[([\w-]+)"
)
MAX_SAMPLE_BYTES = 3 * 1024 * 1024


def read_logs(application):
    return [(node, path, path.read_text(encoding="utf-8"))
            for node, root in ROOTS.items()
            for path in sorted((root / application).glob("container_*/syslog"))]


def inspect(lines, end=None):
    assignments, running, gaps = {}, {}, {}
    for line in lines:
        if not HEADER.match(line):
            continue
        ts = datetime.strptime(line[:23], "%Y-%m-%d %H:%M:%S,%f")
        if matched := ASSIGNMENT.search(line):
            assignments[matched[1]] = (matched[2], matched[3].lower())
        if matched := PROGRESS.search(line):
            if matched[1] in running:
                previous, _ = running[matched[1]]
                gaps[matched[1]] = max(gaps.get(matched[1], 0), (ts - previous).total_seconds())
                running[matched[1]] = (ts, True)
        if matched := TRANSITION.search(line):
            attempt, old, new = matched.groups()
            if new == "RUNNING":
                running[attempt] = (ts, False)
            elif attempt in running and (old == "RUNNING" or new.startswith(("FAIL", "KILL", "SUCCESS"))):
                previous, _ = running.pop(attempt)
                gaps[attempt] = max(gaps.get(attempt, 0), (ts - previous).total_seconds())
    if end is not None:
        for attempt, (previous, _) in running.items():
            gaps[attempt] = max(gaps.get(attempt, 0), (end - previous).total_seconds())
    return assignments, running, gaps


def target(logs):
    locations = {path.parent.name: node for node, path, _ in logs}
    masters = [(node, contents) for node, _, contents in logs if "Created MRAppMaster" in contents]
    if len(masters) != 1:
        return None
    master_node, contents = masters[0]
    assigned, running, _ = inspect(contents.splitlines())
    for attempt, (_, has_progress) in running.items():
        container, node = assigned.get(attempt, (None, None))
        if has_progress and node in ROOTS and node != master_node and locations.get(container) == node:
            return {"node": node, "attempt": attempt, "master": master_node}
    return None


def verify(logs, attempt=None):
    end = None
    for _, path, contents in logs:
        headers = 0
        for line in contents.splitlines():
            if HEADER.match(line):
                headers += 1
                ts = datetime.strptime(line[:23], "%Y-%m-%d %H:%M:%S,%f")
                if end is None or ts > end:
                    end = ts
            elif TIMESTAMP_START.match(line) or (not headers and line.strip()):
                raise ValueError(f"{path}: unrecognized log header: {line!r}")
        if not headers:
            raise ValueError(f"{path}: no matching syslog headers")
    if sum(path.stat().st_size for _, path, _ in logs) > MAX_SAMPLE_BYTES:
        raise ValueError("sample exceeds the 3 MiB limit")
    masters = [text for _, _, text in logs if "Created MRAppMaster" in text]
    if not any(PROGRESS.search(text) for text in masters):
        raise ValueError("no ApplicationMaster progress messages")
    if attempt:
        gap = max((inspect(text.splitlines(), end)[2].get(attempt, 0) for text in masters), default=0)
        if gap <= 120:
            raise ValueError(f"{attempt} had only {gap:.1f}s of RUNNING silence; expected over 120s")
    return [str(path) for _, path, _ in logs]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["target", "verify", "connect"])
    parser.add_argument("application", nargs="?")
    parser.add_argument("--attempt")
    args = parser.parse_args()
    if args.mode == "connect":
        url = urlsplit(os.environ["LOGPULSE_URL"])
        with socket.create_connection((url.hostname, url.port or (443 if url.scheme == "https" else 80)), timeout=5):
            print(f"TCP connection succeeded to {url.hostname}")
        return
    if not args.application or not re.fullmatch(r"application_\d+_\d+", args.application):
        parser.error("valid application ID required")
    logs = read_logs(args.application)
    if args.mode == "target":
        print(json.dumps(target(logs)))
    else:
        try:
            print(json.dumps(verify(logs, args.attempt)))
        except ValueError as error:
            parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
