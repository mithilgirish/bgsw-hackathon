"""Optional Jev pre-filter for Agent 2 (USE_JEV=false by default).

PLACEHOLDER: TypeSafe's real request format was not available when this was written. It posts
{"text": ...} to JEV_URL and expects {"escalate": true|false}. Adjust `ask` to their actual API.
It only ever filters Low/Medium windows, and keeps the window if anything goes wrong.
"""
from __future__ import annotations

import httpx
import pandas as pd

from app.config import Settings

MAX_CALLS = 20


def ask(http: httpx.Client, url: str, text: str) -> bool:
    response = http.post(url, json={"text": text})
    response.raise_for_status()
    return bool(response.json().get("escalate", True))


def prefilter(windows: list[dict], events: pd.DataFrame, settings: Settings) -> tuple[list[dict], str]:
    if not settings.jev_url or not settings.jev_api_key:
        return windows, "Jev enabled but JEV_URL/JEV_API_KEY are empty; skipped."
    lines = dict(zip(events["event_id"], events["raw_line"]))
    kept, calls = [], 0
    with httpx.Client(timeout=3.0, headers={"Authorization": f"Bearer {settings.jev_api_key}"}) as http:
        for window in windows:
            if window["severity"] != "High" and calls < MAX_CALLS:
                calls += 1
                try:
                    if not ask(http, settings.jev_url, "\n".join(lines[e] for e in window["evidence"])):
                        continue
                except (httpx.HTTPError, ValueError):
                    pass
            kept.append(window)
    return kept, f"Jev screened {calls} windows and dropped {len(windows) - len(kept)}."
