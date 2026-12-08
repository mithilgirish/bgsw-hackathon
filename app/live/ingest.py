"""Receive new container-log lines from Hadoop nodes and store them in order, once each.

A node sends `first_line`, the line number of its first line. A batch that repeats lines already stored (the
node did not see our answer and sent again) stores only the new part. A batch that would leave a hole is
refused with the line number we need next, so the stored file is always an exact copy of the node's file.
"""
from __future__ import annotations

import hmac
import threading
from pathlib import Path

from fastapi import APIRouter, FastAPI, Header, HTTPException

from app.config import get_settings
from contracts.schemas import LiveIngestRequest, LiveIngestResponse

router = APIRouter()


class Gap(Exception):
    def __init__(self, next_line: int):
        self.next_line = next_line


class LiveLogs:
    """Container logs under `root`. Thread-safe: one lock per file."""

    def __init__(self, root: Path):
        self.root = root
        self._guard = threading.Lock()
        self._files: dict[Path, list] = {}  # path -> [lock, lines stored]

    def path(self, application_id: str, container_id: str) -> Path:
        return self.root / application_id / f"{container_id}.log"

    def _entry(self, path: Path) -> list:
        with self._guard:
            if path not in self._files:
                stored = path.read_bytes().count(b"\n") if path.exists() else 0
                self._files[path] = [threading.Lock(), stored]
            return self._files[path]

    def append(self, application_id: str, container_id: str, first_line: int, lines: list[str]) -> tuple[int, int]:
        """(lines newly stored, next line expected). Raises Gap if `first_line` is past the end."""
        path = self.path(application_id, container_id)
        entry = self._entry(path)
        with entry[0]:
            stored = entry[1]
            if first_line > stored:
                raise Gap(stored)
            new = lines[stored - first_line:]
            if new:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("ab") as handle:
                    handle.write(("\n".join(new) + "\n").encode("utf-8"))
                entry[1] = stored + len(new)
            return len(new), entry[1]


_stores: dict[Path, LiveLogs] = {}
_stores_guard = threading.Lock()


def logs_at(root: Path) -> LiveLogs:
    with _stores_guard:
        return _stores.setdefault(root, LiveLogs(root))


def belongs(application_id: str, container_id: str) -> bool:
    """container_[e<epoch>_]<cluster>_<app>_<attempt>_<n> belongs to application_<cluster>_<app>."""
    parts = container_id.removeprefix("container_").split("_")
    if parts[0].startswith("e"):
        parts = parts[1:]
    return application_id == f"application_{parts[0]}_{parts[1]}"


@router.post("/api/live/ingest", response_model=LiveIngestResponse)
def ingest(batch: LiveIngestRequest, authorization: str = Header("")) -> dict:
    settings = get_settings()
    if not settings.live_token:
        raise HTTPException(503, "Live ingest is off: set LIVE_TOKEN on the LogPulse server.")
    if not hmac.compare_digest(authorization.encode(), f"Bearer {settings.live_token}".encode()):
        raise HTTPException(401, "Wrong or missing token.")
    if not belongs(batch.application_id, batch.container_id):
        raise HTTPException(422, "The container does not belong to that application.")
    lines = [line.removesuffix("\r") for line in batch.lines]
    if any("\n" in line or "\r" in line for line in lines):
        raise HTTPException(422, "Send one log line per list item, without line breaks.")
    try:
        logs_at(settings.live_dir).append(batch.application_id, batch.container_id, batch.first_line, lines)
    except Gap as gap:
        raise HTTPException(409, {"message": "Lines are missing before first_line; resend from next_line.",
                                  "next_line": gap.next_line}) from None
    # The whole batch is confirmed: the node's sender checks exactly this, also when it resends.
    return {"received": len(lines), "next_line": batch.first_line + len(lines)}


def create_live_app() -> FastAPI:
    """Only the ingest route, for the port Hadoop nodes can reach. No docs, no other routes."""
    app = FastAPI(title="LogPulse live ingest", docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(router)
    return app
