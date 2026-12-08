"""Hybrid retrieval over one analysed run, plus similar incidents from other runs.

    question -> Query (words, Hadoop expansions, level/node/container hints)
      passages: BM25 (FTS5) + embedding similarity, fused with Reciprocal Rank Fusion, times a per-kind prior
      log lines: BM25 on the question words, BM25 on the expansions, and the evidence lines of the top passages,
                 fused the same way; warnings/errors and matching level/node/container are boosted; at most
                 MAX_PER_TEMPLATE lines of one log pattern, so a retry storm cannot crowd out everything else
      past incidents: summary and root-cause passages of *other* applications, for comparison only
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field

import numpy as np

from app.rag import query as q
from app.rag import store
from app.rag.embeddings import Embedder

RRF_K = 60
MAX_PER_TEMPLATE = 2
CANDIDATES = 40
PAST_ALWAYS_SIMILARITY = 0.6   # share of signals above which a past incident is shown even when not asked


def rrf(rank: int) -> float:
    return 1.0 / (RRF_K + rank)


@dataclass
class Retrieval:
    log_ids: list[str]
    passages: list[dict]
    past: list[dict]
    info: dict = field(default_factory=dict)


def marks(values: list) -> str:
    return ",".join("?" * len(values))


def lexical_docs(conn: sqlite3.Connection, corpus_ids: list[str], match: str | None, limit: int) -> list[int]:
    if not match or not corpus_ids:
        return []
    rows = conn.execute(
        f"SELECT doc_id FROM rag_docs_fts WHERE rag_docs_fts MATCH ? AND corpus_id IN ({marks(corpus_ids)}) "
        "ORDER BY bm25(rag_docs_fts, 2.0, 1.0) LIMIT ?", (match, *corpus_ids, limit)).fetchall()
    return [r[0] for r in rows]


def dense_docs(conn: sqlite3.Connection, corpus_ids: list[str], vector: np.ndarray | None,
               limit: int) -> list[tuple[int, float]]:
    if vector is None:
        return []
    ids, matrix = store.load_vectors(conn, corpus_ids)
    if not ids or matrix.shape[1] != vector.shape[0]:
        return []
    similarity = matrix @ vector
    best = np.argsort(-similarity)[:limit]
    return [(ids[i], float(similarity[i])) for i in best]


LOG_COLUMNS = "event_id, level, node, container_id, template_id, ts"


def lexical_logs(conn: sqlite3.Connection, corpus_id: str, match: str | None, limit: int) -> list[tuple]:
    if not match:
        return []
    return conn.execute(
        f"SELECT {LOG_COLUMNS} FROM rag_logs_fts WHERE rag_logs_fts MATCH ? AND corpus_id = ? "
        "ORDER BY bm25(rag_logs_fts) LIMIT ?", (match, corpus_id, limit)).fetchall()


def logs_by_id(conn: sqlite3.Connection, corpus_id: str, event_ids: list[str]) -> list[tuple]:
    if not event_ids:
        return []
    return conn.execute(f"SELECT {LOG_COLUMNS} FROM rag_logs_fts WHERE corpus_id = ? AND event_id IN "
                        f"({marks(event_ids)})", (corpus_id, *event_ids)).fetchall()


def query_vector(embedder: Embedder | None, query: q.Query) -> np.ndarray | None:
    if embedder is None or query.is_empty:
        return None
    try:
        return embedder.embed([query.semantic_text()])[0]
    except Exception:  # e.g. Ollama went away after indexing: lexical search still works
        return None


def rank_passages(conn: sqlite3.Connection, corpus_ids: list[str], query: q.Query, vector: np.ndarray | None,
                  limit: int) -> list[dict]:
    scores: dict[int, float] = {}
    for rank, doc_id in enumerate(lexical_docs(conn, corpus_ids, q.fts(query), CANDIDATES)):
        scores[doc_id] = scores.get(doc_id, 0.0) + rrf(rank)
    similarity = {}
    for rank, (doc_id, sim) in enumerate(dense_docs(conn, corpus_ids, vector, CANDIDATES)):
        scores[doc_id] = scores.get(doc_id, 0.0) + rrf(rank)
        similarity[doc_id] = sim
    found = store.documents_by_id(conn, list(scores))
    for doc in found.values():
        doc["score"] = round(scores[doc["doc_id"]] * doc["weight"] * query.boost(doc["kind"]) * 100, 3)
    ranked = sorted(found.values(), key=lambda d: -d["score"])
    for doc in ranked:
        doc["similarity"] = round(similarity.get(doc["doc_id"], 0.0), 3)
    return ranked[:limit]


def anchor_passages(conn: sqlite3.Connection, corpus_id: str, query: q.Query, limit: int) -> list[dict]:
    """For questions with no searchable words ("what should I do?"): the run's key passages, by intent."""
    rows = conn.execute("SELECT doc_id FROM rag_documents WHERE corpus_id = ? AND kind IN "
                        "('summary', 'root_cause', 'prediction', 'recommendation') ORDER BY doc_id",
                        (corpus_id,)).fetchall()
    found = store.documents_by_id(conn, [r[0] for r in rows])
    ranked = sorted(found.values(), key=lambda d: -d["weight"] * query.boost(d["kind"]))
    return [{**d, "score": 0.0, "similarity": 0.0} for d in ranked[:limit]]


def rank_logs(conn: sqlite3.Connection, corpus_id: str, query: q.Query, passages: list[dict], limit: int,
              ) -> list[str]:
    scores: dict[str, float] = {}
    meta: dict[str, tuple] = {}

    def add(rows: list[tuple], weight: float) -> None:
        for rank, row in enumerate(rows):
            scores[row[0]] = scores.get(row[0], 0.0) + weight * rrf(rank)
            meta[row[0]] = row

    add(lexical_logs(conn, corpus_id, q.fts(query, with_expansions=False), CANDIDATES), 1.0)
    add(lexical_logs(conn, corpus_id, q.fts(query), CANDIDATES), 0.6)
    evidence: list[str] = []
    for passage in passages:  # the agents' own evidence for the passages that answer the question
        evidence += [e for e in passage["event_ids"][:4] if e not in evidence]
    rows = {row[0]: row for row in logs_by_id(conn, corpus_id, evidence)}
    add([rows[e] for e in evidence if e in rows], 0.8)

    for event_id, (_, level, node, container, _, _) in meta.items():
        boost = 1.5 if level in ("WARN", "ERROR", "FATAL") else 1.0
        if query.levels and level in query.levels:
            boost *= 1.5
        if query.nodes and node in query.nodes:
            boost *= 1.5
        if query.containers and container.lower() in query.containers:
            boost *= 1.5
        scores[event_id] *= boost

    chosen, per_template = [], {}
    for event_id in sorted(scores, key=lambda e: -scores[e]):
        template = meta[event_id][4]
        if per_template.get(template, 0) >= MAX_PER_TEMPLATE:
            continue
        per_template[template] = per_template.get(template, 0) + 1
        chosen.append(event_id)
        if len(chosen) == limit:
            break
    return chosen


def past_incidents(conn: sqlite3.Connection, corpus_id: str, application_id: str, limit: int = 2) -> list[dict]:
    """Earlier analyses of *other* applications with the same diagnosed failure type, ranked by how many of the
    agents' warning signals they share (Jaccard). Text similarity is not used: every root-cause explanation is
    written from the same template, so unrelated incidents read alike."""
    mine = conn.execute("SELECT health, failure_type, signals FROM rag_corpora WHERE corpus_id = ?",
                        (corpus_id,)).fetchone()
    if mine is None or mine[0] == "healthy" or mine[1] in (None, "", "none", "unknown"):
        return []
    my_signals = set(json.loads(mine[2]))
    rows = conn.execute(
        "SELECT corpus_id, application_id, health, signals FROM rag_corpora c WHERE application_id != ? "
        "AND failure_type = ? AND health != 'healthy' AND indexed_at = "
        "(SELECT MAX(indexed_at) FROM rag_corpora d WHERE d.application_id = c.application_id)",
        (application_id, mine[1])).fetchall()
    found = []
    for other_id, other_app, health, signals in rows:
        theirs = set(json.loads(signals))
        overlap = len(my_signals & theirs) / max(len(my_signals | theirs), 1)
        root = conn.execute("SELECT body FROM rag_documents WHERE corpus_id = ? AND kind = 'root_cause'",
                            (other_id,)).fetchone()
        found.append({"application_id": other_app, "health": health, "failure_type": mine[1],
                      "shared_signals": sorted(s.split(":", 1)[1].replace("_", " ") for s in my_signals & theirs),
                      "similarity": round(overlap, 3), "title": f"Earlier {mine[1].replace('_', ' ')} in {other_app}",
                      "text": (root[0] if root else "")[:700]})
    return sorted(found, key=lambda p: -p["similarity"])[:limit]


def retrieve(conn: sqlite3.Connection, corpus_id: str, application_id: str, embedder: Embedder | None,
             question: str, history: list[dict], lines: int, passages: int, with_past: bool) -> Retrieval:
    nodes = [r[0] for r in conn.execute("SELECT DISTINCT node FROM rag_logs_fts WHERE corpus_id = ?", (corpus_id,))]
    query = q.build(question, history, nodes)
    vector = query_vector(embedder, query)
    found = rank_passages(conn, [corpus_id], query, vector, passages) if not query.is_empty else []
    if not found:
        found = anchor_passages(conn, corpus_id, query, passages)
    log_ids = rank_logs(conn, corpus_id, query, found, lines)
    past = past_incidents(conn, corpus_id, application_id) if with_past else []
    if "history" not in query.intents:
        past = [p for p in past if p["similarity"] >= PAST_ALWAYS_SIMILARITY]
    info = {"terms": query.terms, "intents": query.intents, "expansions": query.expansions[:12], "levels": sorted(query.levels),
            "nodes": sorted(query.nodes), "embedder": embedder.name if embedder else None,
            "semantic": vector is not None}
    return Retrieval(log_ids, found, past, info)
