"""What the rest of LogPulse calls: index a finished run, and retrieve context for a chat question."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime

import pandas as pd

from app.config import Settings
from app.rag import documents, embeddings, retriever, store
from app.rag.config import rag_settings

log = logging.getLogger("logpulse.rag")
VOLATILE = {"run_id", "created_at", "timings", "execution_mode", "scenario_id"}
EVENT_ID_RE = re.compile(r"\[?\bE\d{6}\b\]?")
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


@dataclass
class ChatContext:
    log_ids: list[str]        # ranked; every id exists in this run's event table
    passages: list[dict]      # agent-output passages of this run
    past: list[dict]          # similar incidents in other applications (comparison only)
    info: dict


def corpus_key(result: dict) -> str:
    """Same application + same findings -> same corpus, so a cached re-run does not index twice."""
    content = {k: v for k, v in result.items() if k not in VOLATILE}
    content["recommendations"] = [{k: v for k, v in r.items() if k != "decision"} for r in result["recommendations"]]
    digest = hashlib.sha256(json.dumps(content, sort_keys=True, default=str).encode()).hexdigest()[:20]
    return f"{store.SCHEMA_VERSION}-{digest}"


def _lock(corpus_id: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(corpus_id, threading.Lock())


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def index_run(result: dict, events: pd.DataFrame, settings: Settings, rebuild: bool = False) -> dict:
    """Store one analysis for retrieval. Idempotent; safe to call from several threads. `rebuild` re-indexes."""
    cfg = rag_settings(settings)
    if not cfg.enabled:
        return {"status": "disabled"}
    corpus_id, started = corpus_key(result), time.perf_counter()
    with _lock(corpus_id):
        with store.connect(cfg.db_path) as conn:
            store.ensure_schema(conn)
            if rebuild:
                store.delete_corpus(conn, corpus_id)
            elif store.corpus_exists(conn, corpus_id):
                store.link_run(conn, result["run_id"], corpus_id, now())
                return {"status": "reused", "corpus_id": corpus_id}
        docs = documents.agent_documents(result) + documents.template_documents(events)
        logs = documents.log_rows(events)
        embedder = embeddings.for_indexing(cfg)
        vectors = embedder.embed([f"{d.title}. {d.body}" for d in docs])
        with store.connect(cfg.db_path) as conn:
            store.write_corpus(conn, corpus_id, result["application_id"], result["summary"]["health"],
                               result["summary"]["predicted_failure_type"], documents.incident_signals(result),
                               embedder.name, docs, vectors, logs, now())
            store.link_run(conn, result["run_id"], corpus_id, now())
    took = round((time.perf_counter() - started) * 1000, 1)
    log.info("RAG indexed run %s: %d passages, %d log lines, %s, %.0f ms",
             result["run_id"], len(docs), len(logs), embedder.name, took)
    return {"status": "indexed", "corpus_id": corpus_id, "documents": len(docs), "log_lines": len(logs),
            "embedder": embedder.name, "duration_ms": took}


def ensure_indexed(result: dict, events: pd.DataFrame | None, settings: Settings, load_events=None) -> str | None:
    cfg = rag_settings(settings)
    with store.connect(cfg.db_path) as conn:
        store.ensure_schema(conn)
        corpus_id = store.corpus_for_run(conn, result["run_id"])
    if corpus_id:
        return corpus_id
    if events is None:
        events = load_events(result)
    return index_run(result, events, settings).get("corpus_id")


def chat_context(message: str, history: list[dict], result: dict, events: pd.DataFrame,
                 settings: Settings) -> ChatContext:
    """Retrieve what the Advisor needs for one chat question. Indexes the run first if that has not happened."""
    cfg = rag_settings(settings)
    started = time.perf_counter()
    corpus_id = ensure_indexed(result, events, settings)
    if corpus_id is None:
        raise RuntimeError("RAG index unavailable")
    with store.connect(cfg.db_path) as conn:
        name = conn.execute("SELECT embedder FROM rag_corpora WHERE corpus_id = ?", (corpus_id,)).fetchone()[0]
        found = retriever.retrieve(conn, corpus_id, result["application_id"], embeddings.by_name(name, cfg),
                                   message, history, cfg.lines, cfg.passages, cfg.past_incidents)
    known = set(events["event_id"])  # only ids of this run can be cited
    found.info["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
    return ChatContext([e for e in found.log_ids if e in known], found.passages, found.past, found.info)


def prompt_context(context: ChatContext) -> list[dict]:
    """Retrieved passages as compact JSON for the Advisor prompt. Past incidents carry no citable ids."""
    items = [{"source": "this run", "kind": p["kind"], "title": p["title"], "text": p["body"][:600]}
             for p in context.passages]
    items += [{"source": f"another application ({p['application_id']}), for comparison only, not evidence",
               "title": p["title"], "text": EVENT_ID_RE.sub("", p["text"])} for p in context.past]
    return items


def prompt_block(context: ChatContext) -> str:
    """Passages quote log text, so they go inside <log_evidence> like the log lines, with '<' neutralised."""
    items = prompt_context(context)
    if not items:
        return ""
    body = json.dumps(items, ensure_ascii=False).replace("<", "&lt;")
    return f"Retrieved context (agent findings and log summaries):\n<log_evidence>\n{body}\n</log_evidence>\n\n"


def status(settings: Settings) -> dict:
    cfg = rag_settings(settings)
    if not cfg.enabled:
        return {"enabled": False}
    with store.connect(cfg.db_path) as conn:
        store.ensure_schema(conn)
        found = store.stats(conn)
    return {"enabled": True, "database": cfg.db_path.name, "embedder_setting": cfg.embedder, **found}
