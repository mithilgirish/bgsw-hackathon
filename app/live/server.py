"""The listener Hadoop nodes send to: a second, minimal server on its own port, in a background thread."""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

import uvicorn

from app.config import Settings
from app.live.ingest import create_live_app

log = logging.getLogger("logpulse.live")
listening: str | None = None  # the address nodes can send to, once the listener is up


def start(settings: Settings) -> Callable[[], None] | None:
    """Start listening if LIVE_LISTEN is set. Returns a function that stops it, or None."""
    global listening
    if not settings.live_listen:
        return None
    if not settings.live_token:
        log.warning("LIVE_LISTEN is set but LIVE_TOKEN is empty, so live ingest was not started.")
        return None
    host, _, port = settings.live_listen.rpartition(":")
    server = uvicorn.Server(uvicorn.Config(create_live_app(), host=host or "0.0.0.0", port=int(port),
                                           log_level="warning", access_log=False))
    # In a thread that is not the main one, uvicorn leaves the API's signal handling alone.
    thread = threading.Thread(target=server.run, name="logpulse-live", daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.05)
    if server.started:
        listening = settings.live_listen
        log.warning("Live ingest is listening on %s:%s", host or "0.0.0.0", port)
    else:
        log.error("Live ingest could not listen on %s (port in use?). Analyses still work.", settings.live_listen)

    def stop() -> None:
        global listening
        listening = None
        server.should_exit = True
        thread.join(timeout=5)

    return stop
