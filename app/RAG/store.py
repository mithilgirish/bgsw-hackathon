"""SQLite storage for RAG. Lives in the shared LogPulse database; every table is prefixed `rag_`.

    rag_corpora     one row per distinct analysis (same application + same findings = same corpus)
    rag_runs        run_id -> corpus (cached re-runs of an application share one corpus)
    rag_documents   agent-output passages and log-template summaries, with the event_ids they refer to
    rag_docs_fts    full-text index (BM25) over rag_documents
    rag_vectors     one embedding per document
    rag_logs_fts    full-text index over every parsed log line, with its metadata
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

SCHEMA_VERSION = "1"

SCHEMA = """
CREATE TABLE IF NOT EXISTS rag_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rag_corpora (
    corpus_id TEXT PRIMARY KEY, application_id TEXT NOT NULL, health TEXT, failure_type TEXT,
    signals TEXT NOT NULL, embedder TEXT NOT NULL, documents INTEGER NOT NULL, log_lines INTEGER NOT NULL,
    indexed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rag_runs (
    run_id TEXT PRIMARY KEY, corpus_id TEXT NOT NULL REFERENCES rag_corpora(corpus_id) ON DELETE CASCADE,
    indexed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rag_documents (
    doc_id INTEGER PRIMARY KEY, corpus_id TEXT NOT NULL REFERENCES rag_corpora(corpus_id) ON DELETE CASCADE,
    kind TEXT NOT NULL, ref TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
    event_ids TEXT NOT NULL, timestamp TEXT, weight REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS rag_documents_corpus ON rag_documents (corpus_id, kind);
CREATE TABLE IF NOT EXISTS rag_vectors (
    doc_id INTEGER PRIMARY KEY REFERENCES rag_documents(doc_id) ON DELETE CASCADE,
    corpus_id TEXT NOT NULL, dim INTEGER NOT NULL, vector BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS rag_vectors_corpus ON rag_vectors (corpus_id);
CREATE VIRTUAL TABLE IF NOT EXISTS rag_docs_fts USING fts5(
    title, body, doc_id UNINDEXED, corpus_id UNINDEXED, tokenize = 'porter unicode61'
);
CREATE VIRTUAL TABLE IF NOT EXISTS rag_logs_fts USING fts5(
    text, corpus_id UNINDEXED, event_id UNINDEXED, ts UNINDEXED, level UNINDEXED, node UNINDEXED,
    container_id UNINDEXED, template_id UNINDEXED, tokenize = 'porter unicode61'
);
"""


@dataclass
class Document:
    kind: str                 # summary | root_cause | prediction | recommendation | anomaly | timeline | ...
    ref: str                  # id inside the result, e.g. "P1", "R2", a graph node id
    title: str
    body: str
    event_ids: list[str] = field(default_factory=list)
    timestamp: str | None = None
    weight: float = 1.0       # prior importance of the kind


@dataclass
class LogRow:
    event_id: str
    ts: str
    level: str
    node: str
    container_id: str
    template_id: int
    text: str


@contextmanager
def connect(path: Path) -> Iterator[sqlite3.Connection]:
    """Short-lived connection: safe to use from the API threads and the background indexer at once."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    try:
        conn.execute("PRAGMA journal_mode=WAL")   # readers do not block the indexer
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    # OR IGNORE: the background indexer and a chat request may create the tables at the same moment.
    conn.execute("INSERT OR IGNORE INTO rag_meta VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
    found = conn.execute("SELECT value FROM rag_meta WHERE key = 'schema_version'").fetchone()
    if found[0] != SCHEMA_VERSION:
        raise RuntimeError(f"RAG schema {found[0]} in the database, code expects {SCHEMA_VERSION}")


def corpus_for_run(conn: sqlite3.Connection, run_id: str) -> str | None:
    row = conn.execute("SELECT corpus_id FROM rag_runs WHERE run_id = ?", (run_id,)).fetchone()
    return row[0] if row else None


def corpus_exists(conn: sqlite3.Connection, corpus_id: str) -> bool:
    return conn.execute("SELECT 1 FROM rag_corpora WHERE corpus_id = ?", (corpus_id,)).fetchone() is not None


def link_run(conn: sqlite3.Connection, run_id: str, corpus_id: str, at: str) -> None:
    conn.execute("INSERT OR REPLACE INTO rag_runs VALUES (?, ?, ?)", (run_id, corpus_id, at))


def delete_corpus(conn: sqlite3.Connection, corpus_id: str) -> None:
    conn.execute("DELETE FROM rag_docs_fts WHERE corpus_id = ?", (corpus_id,))
    conn.execute("DELETE FROM rag_logs_fts WHERE corpus_id = ?", (corpus_id,))
    conn.execute("DELETE FROM rag_corpora WHERE corpus_id = ?", (corpus_id,))  # cascades to the rest


def write_corpus(conn: sqlite3.Connection, corpus_id: str, application_id: str, health: str, failure_type: str,
                 signals: list[str], embedder: str, docs: list[Document], vectors: np.ndarray, logs: list[LogRow],
                 at: str) -> None:
    delete_corpus(conn, corpus_id)
    conn.execute("INSERT INTO rag_corpora VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (corpus_id, application_id, health, failure_type, json.dumps(signals), embedder, len(docs),
                  len(logs), at))
    for doc, vector in zip(docs, vectors):
        doc_id = conn.execute(
            "INSERT INTO rag_documents (corpus_id, kind, ref, title, body, event_ids, timestamp, weight) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (corpus_id, doc.kind, doc.ref, doc.title, doc.body, json.dumps(doc.event_ids), doc.timestamp, doc.weight),
        ).lastrowid
        conn.execute("INSERT INTO rag_docs_fts VALUES (?, ?, ?, ?)", (doc.title, doc.body, doc_id, corpus_id))
        conn.execute("INSERT INTO rag_vectors VALUES (?, ?, ?, ?)",
                     (doc_id, corpus_id, int(vector.shape[0]), vector.astype(np.float16).tobytes()))
    conn.executemany(
        "INSERT INTO rag_logs_fts VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [(r.text, corpus_id, r.event_id, r.ts, r.level, r.node, r.container_id, r.template_id) for r in logs],
    )


def load_vectors(conn: sqlite3.Connection, corpus_ids: list[str],
                 kinds: tuple[str, ...] = ()) -> tuple[list[int], np.ndarray]:
    if not corpus_ids:
        return [], np.zeros((0, 0), dtype=np.float32)
    marks = ",".join("?" * len(corpus_ids))
    sql = f"SELECT v.doc_id, v.vector FROM rag_vectors v JOIN rag_documents d USING (doc_id) WHERE v.corpus_id IN ({marks})"
    if kinds:
        sql += f" AND d.kind IN ({','.join('?' * len(kinds))})"
    rows = conn.execute(sql, (*corpus_ids, *kinds)).fetchall()
    if not rows:
        return [], np.zeros((0, 0), dtype=np.float32)
    return [r[0] for r in rows], np.stack([np.frombuffer(r[1], dtype=np.float16) for r in rows]).astype(np.float32)


def documents_by_id(conn: sqlite3.Connection, doc_ids: list[int]) -> dict[int, dict]:
    if not doc_ids:
        return {}
    marks = ",".join("?" * len(doc_ids))
    rows = conn.execute(
        "SELECT d.doc_id, d.corpus_id, d.kind, d.ref, d.title, d.body, d.event_ids, d.timestamp, d.weight, "
        f"c.application_id FROM rag_documents d JOIN rag_corpora c USING (corpus_id) WHERE d.doc_id IN ({marks})",
        doc_ids,
    ).fetchall()
    keys = ("doc_id", "corpus_id", "kind", "ref", "title", "body", "event_ids", "timestamp", "weight", "application_id")
    found = {r[0]: dict(zip(keys, r)) for r in rows}
    for doc in found.values():
        doc["event_ids"] = json.loads(doc["event_ids"])
    return found


def stats(conn: sqlite3.Connection) -> dict:
    corpora = conn.execute("SELECT COUNT(*), COALESCE(SUM(documents), 0), COALESCE(SUM(log_lines), 0) "
                           "FROM rag_corpora").fetchone()
    runs = conn.execute("SELECT COUNT(*) FROM rag_runs").fetchone()[0]
    embedders = dict(conn.execute("SELECT embedder, COUNT(*) FROM rag_corpora GROUP BY embedder").fetchall())
    return {"corpora": corpora[0], "documents": corpora[1], "log_lines": corpora[2], "runs": runs,
            "embedders": embedders}
