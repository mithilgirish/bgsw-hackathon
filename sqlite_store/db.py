"""Parsed events and agent outputs, kept for grounding and for the Advisor's retrieval.

The file is sqlite_store/pipeline.db when the app uses the repo data directory.
Tests point LOGPULSE_DATA_DIR at a temp folder, and then the file lives under that folder.
RAG tables (rag_*) share this same file.
"""
from __future__ import annotations

import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]

SCHEMA = """
CREATE TABLE IF NOT EXISTS pipeline_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS parsed_events (
    log_set TEXT NOT NULL,
    application_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    ts TEXT,
    level TEXT,
    component TEXT,
    service TEXT,
    node TEXT,
    container_id TEXT,
    template_id INTEGER,
    message TEXT,
    raw_line TEXT,
    PRIMARY KEY (log_set, event_id)
);
CREATE TABLE IF NOT EXISTS agent_stages (
    run_id TEXT NOT NULL,
    agent TEXT NOT NULL,
    status TEXT NOT NULL,
    duration_ms REAL NOT NULL,
    output TEXT NOT NULL,
    saved_at REAL NOT NULL,
    PRIMARY KEY (run_id, agent)
);
CREATE TABLE IF NOT EXISTS kafka_inbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic TEXT NOT NULL,
    run_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    received_at REAL NOT NULL
);
"""


def database_path(data_dir: Path | None = None) -> Path:
    explicit = os.getenv("LOGPULSE_DB_PATH", "").strip()
    if explicit:
        return Path(explicit)
    if data_dir is not None and data_dir.resolve() != (ROOT / "data").resolve():
        return data_dir / "sqlite" / "pipeline.db"
    return ROOT / "sqlite_store" / "pipeline.db"


@contextmanager
def connect(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        conn.executescript(SCHEMA)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def save_parsed(data_dir: Path, log_set: str, application_id: str, events: pd.DataFrame) -> None:
    """Agent 1's parsed lines. The same log set is written once."""
    path = database_path(data_dir)
    with connect(path) as conn:
        already = conn.execute("SELECT 1 FROM parsed_events WHERE log_set = ? LIMIT 1", (log_set,)).fetchone()
        if already:
            return
        rows = []
        for record in events.itertuples(index=False):
            ts = getattr(record, "ts", None)
            stamp = ts.isoformat(timespec="milliseconds") if hasattr(ts, "isoformat") else (None if ts is None else str(ts))
            message = getattr(record, "raw_message", None)
            raw = getattr(record, "raw_line", None) or message
            rows.append((
                log_set, application_id, record.event_id, stamp, getattr(record, "level", None),
                getattr(record, "component", None), getattr(record, "service", None),
                getattr(record, "host_node", None), getattr(record, "container_id", None),
                None if pd.isna(getattr(record, "template_id", None)) else int(record.template_id),
                None if message is None or (isinstance(message, float) and pd.isna(message)) else str(message),
                None if raw is None or (isinstance(raw, float) and pd.isna(raw)) else str(raw),
            ))
        conn.executemany(
            "INSERT OR IGNORE INTO parsed_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)


def save_agent(data_dir: Path, run_id: str, agent: str, status: str, duration_ms: float, output: str) -> None:
    with connect(database_path(data_dir)) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO agent_stages VALUES (?, ?, ?, ?, ?, ?)",
            (run_id, agent, status, duration_ms, output, time.time()))


def save_inbox(data_dir: Path, topic: str, run_id: str, payload: str) -> None:
    with connect(database_path(data_dir)) as conn:
        conn.execute(
            "INSERT INTO kafka_inbox (topic, run_id, payload, received_at) VALUES (?, ?, ?, ?)",
            (topic, run_id, payload, time.time()))
