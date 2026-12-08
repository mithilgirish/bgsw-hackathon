"""SQLite store: parsed log lines, every agent's output, finished analyses and what grounds them.

One file under data/db/. Each call opens its own connection, so it is safe to use from any thread.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pandas as pd

SCHEMA = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
SCHEMA_VERSION = 2
KEEP_RUNS = 100                 # least recently used analyses beyond this are deleted
RETRY_EXPLANATION_AFTER = 300   # seconds between attempts to replace a template explanation
BUSY_TIMEOUT_MS = 10_000

# column in `events` -> column of Agent 1's table
EVENT_COLUMNS = {
    "event_id": "event_id", "ts": "ts", "level": "level", "component": "component", "service": "service",
    "node": "host_node", "container_id": "container_id", "template_id": "template_id",
    "template_text": "template_text", "exception_type": "exception_type", "signal": "signal",
    "message": "raw_message", "raw_line": "raw_line", "stack_trace": "trace", "line_no": "line_no",
}


def to_json(value) -> str:
    """Agent outputs hold timestamps, sets and numpy numbers."""
    def plain(item):
        if isinstance(item, set):
            return sorted(item, key=str)
        if hasattr(item, "isoformat"):
            return item.isoformat()
        return item.item() if hasattr(item, "item") else str(item)

    return json.dumps(value, default=plain)


def findings(result: dict) -> Iterator[tuple[str, str, str, list[str]]]:
    """(kind, ref, text, event_ids) for everything in a result that cites the logs."""
    root = result["root_cause"]
    yield "root_cause", "root", root["explanation"], root["evidence"]
    for item in result["anomalies"]:
        yield ("anomaly", item["id"], f"{item['kind'].replace('_', ' ')} on {item['node']} ({item['severity']})",
               item["evidence"])
    for item in result["predictions"]:
        yield ("prediction", item["id"],
               f"{item['risk_level']} risk of {item['failure_type'].replace('_', ' ')} "
               f"on {item['target_type']} {item['target']}",
               [*item["evidence"], *item.get("warning_evidence", [])])
    for item in result["recommendations"]:
        yield "recommendation", item["id"], f"{item['title']}. {item['why']}", item["evidence"]
    for item in result["evidence_graph"]["nodes"]:
        yield "graph_node", item["id"], item["label"], item["event_ids"]
    yield "summary", "advisor", result["advisor_summary"]["text"], root["evidence"]


class Store:
    def __init__(self, path: Path):
        self.path = path

    # ------------------------------------------------------------ connection

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """One transaction: committed on success, rolled back on error, always closed."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=BUSY_TIMEOUT_MS / 1000)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA synchronous = NORMAL")
            if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                db.execute("PRAGMA journal_mode = WAL")  # readers do not wait for the writer
                db.executescript(f"BEGIN IMMEDIATE;\n{SCHEMA}\nPRAGMA user_version = {SCHEMA_VERSION};\nCOMMIT;")
            with db:
                yield db
        finally:
            db.close()

    # ------------------------------------------------------------ runs

    def start_run(self, run_id: str, scenario_id: str, application_id: str, mode: str, fingerprint: str,
                  log_set: str) -> None:
        moment = time.time()
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO runs (run_id, scenario_id, application_id, execution_mode, fingerprint, "
                "log_set, state, created_at, used_at) VALUES (?, ?, ?, ?, ?, ?, 'running', ?, ?)",
                (run_id, scenario_id, application_id, mode, fingerprint, log_set, moment, moment))

    def finish_run(self, run_id: str, result: dict, *, reusable: bool, explanation_pending: bool = False) -> None:
        moment = time.time()
        with self.connect() as db:
            db.execute(
                "UPDATE runs SET state = 'completed', error = NULL, result = ?, reusable = ?, "
                "explanation_pending = ?, explanation_tried_at = ?, finished_at = ?, used_at = ? WHERE run_id = ?",
                (to_json(result), int(reusable), int(explanation_pending), moment, moment, moment, run_id))
            db.execute("DELETE FROM findings WHERE run_id = ?", (run_id,))
            for kind, ref, text, event_ids in findings(result):
                db.execute("INSERT OR REPLACE INTO findings VALUES (?, ?, ?, ?)", (run_id, kind, ref, text))
                db.executemany("INSERT OR IGNORE INTO evidence VALUES (?, ?, ?, ?, ?)",
                               [(run_id, kind, ref, event_id, i) for i, event_id in enumerate(event_ids)])
        self.prune()

    def fail_run(self, run_id: str, error: str) -> None:
        with self.connect() as db:
            db.execute("UPDATE runs SET state = 'failed', error = ?, finished_at = ? WHERE run_id = ?",
                       (error[:300], time.time(), run_id))

    def mark_interrupted(self) -> None:
        """At startup: a run still marked running belongs to a process that is gone."""
        with self.connect() as db:
            db.execute("UPDATE runs SET state = 'failed', error = 'The server stopped during this run.' "
                       "WHERE state = 'running'")

    def find_reusable(self, fingerprint: str) -> dict | None:
        """The newest saved analysis of exactly these inputs, or None."""
        with self.connect() as db:
            row = db.execute(
                "SELECT run_id, result, explanation_pending, explanation_tried_at FROM runs "
                "WHERE fingerprint = ? AND reusable = 1 ORDER BY finished_at DESC LIMIT 1", (fingerprint,)).fetchone()
            if row is None:
                return None
            moment = time.time()
            db.execute("UPDATE runs SET used_at = ? WHERE run_id = ?", (moment, row["run_id"]))
        due = bool(row["explanation_pending"]) and moment - row["explanation_tried_at"] >= RETRY_EXPLANATION_AFTER
        return {"run_id": row["run_id"], "result": json.loads(row["result"]), "retry_explanation": due}

    def explanation_tried(self, run_id: str) -> None:
        with self.connect() as db:
            db.execute("UPDATE runs SET explanation_tried_at = ? WHERE run_id = ?", (time.time(), run_id))

    def get_run(self, run_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT state, error, result FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        return {"state": row["state"], "error": row["error"],
                "result": json.loads(row["result"]) if row["result"] else None}

    def prune(self, keep: int = KEEP_RUNS) -> None:
        with self.connect() as db:
            runs = [row[0] for row in db.execute(
                "DELETE FROM runs WHERE state != 'running' AND run_id NOT IN "
                "(SELECT run_id FROM runs WHERE state != 'running' ORDER BY used_at DESC LIMIT ?) "
                "RETURNING run_id", (keep,)).fetchall()]
            log_sets = [row[0] for row in db.execute(
                "DELETE FROM log_sets WHERE log_set NOT IN (SELECT log_set FROM runs) RETURNING log_set").fetchall()]
            self._drop_vectors(db, runs + log_sets)

    # ------------------------------------------------------------ agent data

    def save_events(self, log_set: str, application_id: str, events: pd.DataFrame) -> None:
        """Agent 1's parsed lines. Stored once per set of log files."""
        with self.connect() as db:
            added = db.execute("INSERT OR IGNORE INTO log_sets VALUES (?, ?, ?, ?)",
                               (log_set, application_id, len(events), time.time())).rowcount
            if not added:
                return
            columns = []
            for name in EVENT_COLUMNS.values():
                series = events[name]
                if name == "ts":
                    series = series.dt.strftime("%Y-%m-%dT%H:%M:%S.%f").str[:-3]
                columns.append(series.astype(object).where(series.notna(), None).tolist())
            db.executemany(
                f"INSERT INTO events (log_set, {', '.join(EVENT_COLUMNS)}) "
                f"VALUES ({', '.join('?' * (len(EVENT_COLUMNS) + 1))})",
                [(log_set, *row) for row in zip(*columns)])

    def save_agent_output(self, run_id: str, agent: str, status: str, duration_ms: float, output: str) -> None:
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO agent_outputs VALUES (?, ?, ?, ?, ?, ?)",
                       (run_id, agent, status, duration_ms, output, time.time()))

    def save_inbox(self, topic: str, run_id: str, payload: str) -> None:
        with self.connect() as db:
            db.execute("INSERT INTO kafka_inbox (topic, run_id, payload, received_at) VALUES (?, ?, ?, ?)",
                       (topic, run_id, payload, time.time()))

    def copy_agent_outputs(self, source: str, target: str) -> None:
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO agent_outputs SELECT ?, agent, status, duration_ms, output, saved_at "
                       "FROM agent_outputs WHERE run_id = ?", (target, source))

    def agent_outputs(self, run_id: str) -> dict[str, dict]:
        with self.connect() as db:
            rows = db.execute("SELECT agent, status, duration_ms, output FROM agent_outputs WHERE run_id = ?",
                              (run_id,)).fetchall()
        return {row["agent"]: {"status": row["status"], "duration_ms": row["duration_ms"],
                               "output": json.loads(row["output"])} for row in rows}

    # ------------------------------------------------------------ grounding and search

    def evidence_for(self, run_id: str, kind: str, ref: str) -> list[dict]:
        """The log lines behind one finding, in the order the finding lists them."""
        with self.connect() as db:
            rows = db.execute(
                "SELECT events.* FROM evidence "
                "JOIN runs ON runs.run_id = evidence.run_id "
                "JOIN events ON events.log_set = runs.log_set AND events.event_id = evidence.event_id "
                "WHERE evidence.run_id = ? AND evidence.kind = ? AND evidence.ref = ? ORDER BY evidence.position",
                (run_id, kind, ref)).fetchall()
        return [dict(row) for row in rows]

    def search_events(self, run_id: str, query: str, limit: int = 20) -> list[dict]:
        """Best-matching lines of a run's logs. The query is plain words, not FTS syntax."""
        words = re.findall(r"\w+", query)
        if not words:
            return []
        match = " OR ".join(f'"{word}"' for word in words)
        with self.connect() as db:
            rows = db.execute(
                "SELECT events.* FROM events_fts JOIN events ON events.id = events_fts.rowid "
                "WHERE events_fts MATCH ? AND events.log_set = (SELECT log_set FROM runs WHERE run_id = ?) "
                "ORDER BY events_fts.rank LIMIT ?", (match, run_id, limit)).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------ decisions and chat

    def add_decision(self, run_id: str, recommendation_id: str, decision: str) -> None:
        with self.connect() as db:
            db.execute("INSERT INTO decisions (run_id, recommendation_id, decision, decided_at) VALUES (?, ?, ?, ?)",
                       (run_id, recommendation_id, decision, time.time()))

    def decisions(self, run_id: str) -> dict[str, str]:
        """The latest decision per recommendation."""
        with self.connect() as db:
            rows = db.execute("SELECT recommendation_id, decision FROM decisions WHERE run_id = ? ORDER BY id",
                              (run_id,)).fetchall()
        return {row["recommendation_id"]: row["decision"] for row in rows}

    def add_chat(self, run_id: str, question: str, answer: dict) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO chat_turns (run_id, question, answer, provider, citations, created_at) "
                "SELECT ?, ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM runs WHERE run_id = ?)",
                (run_id, question, answer["answer"], answer["provider_used"],
                 to_json([c["event_id"] for c in answer["citations"]]), time.time(), run_id))

    # ------------------------------------------------------------ vectors (for retrieval later)

    @staticmethod
    def _load_vector_extension(db: sqlite3.Connection) -> None:
        try:
            import sqlite_vec

            db.enable_load_extension(True)
            try:
                sqlite_vec.load(db)
            finally:
                db.enable_load_extension(False)
        except (ImportError, AttributeError, sqlite3.OperationalError) as error:
            raise RuntimeError(f"Vector search is not available: {error}") from error

    def add_vectors(self, model: str, items: list[dict]) -> None:
        """items: {kind, scope, ref, text, embedding}. Adding the same (kind, scope, ref) again replaces it."""
        if not items:
            return
        with self.connect() as db:
            self._load_vector_extension(db)
            for item in items:
                embedding = [float(x) for x in item["embedding"]]
                key = (model, item["kind"], item["scope"], item["ref"])
                old = db.execute("SELECT id, dim FROM vector_items WHERE model = ? AND kind = ? AND scope = ? "
                                 "AND ref = ?", key).fetchone()
                if old:
                    db.execute(f"DELETE FROM vectors_{old['dim']} WHERE rowid = ?", (old["id"],))
                    db.execute("DELETE FROM vector_items WHERE id = ?", (old["id"],))
                table = f"vectors_{len(embedding)}"
                db.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS {table} USING vec0("
                           f"embedding float[{len(embedding)}] distance_metric=cosine, model text, kind text, scope text)")
                row = db.execute("INSERT INTO vector_items (model, dim, kind, scope, ref, text) "
                                 "VALUES (?, ?, ?, ?, ?, ?)",
                                 (model, len(embedding), item["kind"], item["scope"], item["ref"], item["text"]))
                db.execute(f"INSERT INTO {table} (rowid, embedding, model, kind, scope) VALUES (?, ?, ?, ?, ?)",
                           (row.lastrowid, json.dumps(embedding), model, item["kind"], item["scope"]))

    def search_vectors(self, model: str, embedding: list[float], k: int = 10, kind: str | None = None,
                       scope: str | None = None) -> list[dict]:
        """Nearest items by cosine distance (0 = same direction)."""
        wanted = [float(x) for x in embedding]
        table = f"vectors_{len(wanted)}"
        with self.connect() as db:
            self._load_vector_extension(db)
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone():
                return []
            filters = {"model": model, "kind": kind, "scope": scope}
            used = {name: value for name, value in filters.items() if value is not None}
            where = "".join(f" AND {name} = ?" for name in used)
            near = db.execute(f"SELECT rowid, distance FROM {table} WHERE embedding MATCH ? AND k = ?{where} "
                              "ORDER BY distance", (json.dumps(wanted), k, *used.values())).fetchall()
            found = []
            for row in near:
                item = db.execute("SELECT kind, scope, ref, text FROM vector_items WHERE id = ?",
                                  (row["rowid"],)).fetchone()
                found.append({**dict(item), "distance": row["distance"]})
        return found

    def _drop_vectors(self, db: sqlite3.Connection, scopes: list[str]) -> None:
        if not scopes:
            return
        marks = ", ".join("?" * len(scopes))
        rows = db.execute(f"SELECT id, dim FROM vector_items WHERE scope IN ({marks})", scopes).fetchall()
        if not rows:
            return
        try:
            self._load_vector_extension(db)
        except RuntimeError:  # leave the vectors: they are only unreachable, not harmful
            return
        for row in rows:
            db.execute(f"DELETE FROM vectors_{row['dim']} WHERE rowid = ?", (row["id"],))
            db.execute("DELETE FROM vector_items WHERE id = ?", (row["id"],))
