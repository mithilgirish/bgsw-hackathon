#!/usr/bin/env python3
"""Start LogPulse with one command.

Frees ports 8000 and 3000, starts the API (which also starts ZooKeeper and Kafka),
then starts the dashboard. Ctrl+C stops both.

    python app.py
"""
from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
API_PORT = int(os.environ.get("API_PORT", "8000"))
WEB_PORT = int(os.environ.get("PORT", "3000"))


def free(port: int) -> None:
    """Stop whatever is already listening, so a second start does not need a manual kill."""
    subprocess.run(["fuser", "-k", f"{port}/tcp"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    listed = subprocess.run(["ss", "-ltnp", f"sport = :{port}"], capture_output=True, text=True, check=False)
    for pid in re.findall(r"pid=(\d+)", listed.stdout):
        try:
            os.kill(int(pid), signal.SIGTERM)
        except OSError:
            pass
    for _ in range(20):
        probe = subprocess.run(["ss", "-ltn", f"sport = :{port}"], capture_output=True, text=True, check=False)
        if str(port) not in probe.stdout:
            return
        time.sleep(0.2)


def wait_for_api(proc: subprocess.Popen) -> None:
    url = f"http://127.0.0.1:{API_PORT}/api/health"
    deadline = time.time() + 600  # the first start may still be downloading ZooKeeper and Kafka
    while time.time() < deadline:
        if proc.poll() is not None:
            sys.exit("The API stopped before it was ready. See the log above.")
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except OSError:
            time.sleep(0.5)
    sys.exit("The API did not answer /api/health in time.")


def main() -> None:
    os.chdir(ROOT)
    print(f"Stopping anything on ports {API_PORT} and {WEB_PORT}")
    free(API_PORT)
    free(WEB_PORT)
    api = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT)],
        cwd=ROOT,
    )
    web: subprocess.Popen | None = None

    def stop(*_args) -> None:
        for proc in (web, api):
            if proc is not None and proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
        raise SystemExit(0)

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    print("Starting the API. ZooKeeper and Kafka start in the background if they are not already up.")
    wait_for_api(api)
    frontend = ROOT / "frontend"
    if not (frontend / "node_modules" / ".bin" / "next").is_file():
        print("Installing the dashboard packages (first time only)")
        subprocess.run(["npm", "ci"], cwd=frontend, check=True)
    print(f"API is up. Starting the dashboard at http://127.0.0.1:{WEB_PORT}")
    web_env = os.environ.copy()
    web_env["LOGPULSE_PYTHON"] = sys.executable  # uploaded logs are analysed with this same interpreter
    web = subprocess.Popen(
        ["npm", "run", "dev", "--", "--port", str(WEB_PORT)], cwd=frontend, env=web_env)
    while True:
        if api.poll() is not None:
            print("The API exited.")
            stop()
        if web.poll() is not None:
            print("The dashboard exited.")
            stop()
        time.sleep(0.5)


if __name__ == "__main__":
    main()
