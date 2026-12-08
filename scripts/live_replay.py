"""Replay a dataset application to the live ingest endpoint, line by line at its original pace (or faster).

It speaks the same protocol as the Hadoop node's sender (infra/hadoop), so the laptop side can be tested
without a cluster. These are recorded 2015 logs: call it a replay, never live data.

    LIVE_TOKEN=... uv run python -m scripts.live_replay --speed 10
    uv run python -m scripts.live_replay --application application_1445087491445_0002 --url http://127.0.0.1:8100
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

BATCH = 500
Send = Callable[[dict], tuple[int, dict]]


def stamp(line: str) -> float | None:
    try:
        return datetime.strptime(line[:23], "%Y-%m-%d %H:%M:%S,%f").timestamp()
    except ValueError:
        return None  # a stack-trace line: it is written with the line before it


def timed_lines(path: Path) -> list[tuple[float, str]]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    first = next((t for t in map(stamp, lines) if t is not None), 0.0)
    timed, last = [], first
    for line in lines:
        last = stamp(line) or last
        timed.append((last, line))
    return timed


def replay(folder: Path, send: Send, speed: float = 1.0, tick: float = 1.0,
           sleep: Callable[[float], None] = time.sleep, say: Callable[[str], None] = print) -> None:
    files = {path.stem: timed_lines(path) for path in sorted(folder.glob("*.log"))}
    start = min(lines[0][0] for lines in files.values() if lines)
    position = dict.fromkeys(files, 0)
    began = time.monotonic()
    while any(position[c] < len(lines) for c, lines in files.items()):
        now = start + (time.monotonic() - began) * speed
        for container, lines in files.items():
            due = position[container]
            while due < len(lines) and lines[due][0] <= now:
                due += 1
            while position[container] < due:
                first = position[container]
                batch = [line for _, line in lines[first:min(due, first + BATCH)]]
                status, body = send({"application_id": folder.name, "container_id": container,
                                     "first_line": first, "lines": batch})
                if status == 200:
                    position[container] = body["next_line"]
                elif status == 409:  # the server has fewer lines than we thought: resend from there
                    position[container] = body["detail"]["next_line"]
                else:
                    say(f"{container}: HTTP {status} {body}. Retrying next tick.")
                    break
        sent = sum(position.values())
        say(f"replay clock {datetime.fromtimestamp(now):%H:%M:%S} · {sent} of "
            f"{sum(map(len, files.values()))} lines sent")
        sleep(tick)


def http_sender(url: str, token: str) -> Send:
    def send(payload: dict) -> tuple[int, dict]:
        request = urllib.request.Request(
            url.rstrip("/") + "/api/live/ingest", data=json.dumps(payload).encode(), method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b"{}")
        except (urllib.error.URLError, OSError) as error:
            return 0, {"error": str(error)}
    return send


def main() -> None:
    from app.config import get_settings
    from app.utils.scenarios import raw_dir

    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--application", default="application_1445182159119_0004", help="default: disk full demo")
    parser.add_argument("--url", default="http://127.0.0.1:8100")
    parser.add_argument("--speed", type=float, default=1.0, help="10 = ten times faster than recorded")
    args = parser.parse_args()
    folder = raw_dir(settings.data_dir) / args.application
    if not folder.is_dir():
        raise SystemExit(f"No logs for {args.application} in {folder.parent}.")
    if not settings.live_token:
        raise SystemExit("Set LIVE_TOKEN (in .env or the environment) to the server's token.")
    replay(folder, http_sender(args.url, settings.live_token), args.speed)


if __name__ == "__main__":
    main()
