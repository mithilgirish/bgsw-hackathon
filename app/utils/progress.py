"""Live progress from inside an agent, whether it runs on this thread or in a worker process.

Agents call `report`. It goes wherever the orchestrator pointed it, or nowhere. It never raises and never
changes what an agent computes.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar

Sink = Callable[[dict], None]
MIN_GAP_SECONDS = 0.05  # between two updates of the same step, so a tight loop cannot flood the stream

_sink: ContextVar[Sink | None] = ContextVar("progress", default=None)
_queue = None  # in a worker process: the way back to the API process
_listeners: dict[str, Sink] = {}


def report(step: str, done: int | None = None, total: int | None = None, facts: dict[str, int | str] | None = None) -> None:
    """`step` says what is happening now; `facts` are values measured so far in this run."""
    sink = _sink.get()
    if sink is not None:
        try:
            sink({"step": step, "done": done, "total": total, "facts": facts or {}})
        except Exception:  # losing a progress message must not lose the analysis
            pass


@contextmanager
def reporting_to(sink: Sink):
    last = ["", 0.0]

    def throttled(update: dict) -> None:
        moment = time.monotonic()
        unfinished = update["done"] is not None and update["done"] != update["total"]
        if unfinished and update["step"] == last[0] and moment - last[1] < MIN_GAP_SECONDS:
            return
        last[:] = update["step"], moment
        sink(update)

    token = _sink.set(throttled)
    try:
        yield
    finally:
        _sink.reset(token)


def run_here(sink: Sink, function, *args):
    """For agents on a thread of this process."""
    with reporting_to(sink):
        return function(*args)


# ------------------------------------------------------------------ worker processes

def connect(queue) -> None:
    """Process-pool initializer."""
    global _queue
    _queue = queue


def run_in_worker(token: str, function, *args):
    with reporting_to(lambda update: _queue.put((token, update))):
        return function(*args)


def listen(queue) -> threading.Thread:
    """In the API process: hand each worker's update to whoever is waiting for that token."""
    def drain() -> None:
        while True:
            try:
                item = queue.get()
            except (EOFError, OSError, ValueError):  # the queue was closed
                return
            if item is None:
                return
            token, update = item
            sink = _listeners.get(token)
            if sink is not None:
                try:
                    sink(update)
                except Exception:
                    pass

    thread = threading.Thread(target=drain, name="logpulse-progress", daemon=True)
    thread.start()
    return thread


@contextmanager
def listening(token: str, sink: Sink):
    _listeners[token] = sink
    try:
        yield
    finally:
        _listeners.pop(token, None)
