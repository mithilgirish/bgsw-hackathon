# `app/rag` — Retrieval for the Advisor

The Advisor's chat answers from **retrieved** evidence: the agents' findings for the run, the log lines behind
them, and similar incidents seen in other runs. Everything is stored in the shared LogPulse SQLite database.

```
run finishes ─► hooks.index_after_run ─► documents.py ─► store.py (SQLite: rag_* tables, FTS5, vectors)
                                                                   ▲
chat question ─► advisor.chat ─► hooks.chat_retrieval ─► retriever.py ─► ranked log lines + passages
                                         │ (any error)                         │
                                         └─► old keyword retrieve()            └─► LLM prompt / template answer
```

## What gets indexed (per run)

| Source | Becomes | Why |
|---|---|---|
| Agent outputs in the `ResultPayload` (summary, root cause, predictions, recommendations, anomaly windows, timeline, evidence-graph nodes, classifier and trained-model findings, node/service health) | one short passage each, keeping the `event_id`s it rests on | answers "why / what / which / when" and leads to the right log lines |
| Every parsed log line (Agent 1's table) | a full-text (BM25) row with level, node, container, template | "show me …" questions and exact citations |
| Every distinct log template | a passage ("seen 476 times on 1 node between …") | a compact layer for similarity search |

The scenario picked in the UI is the true label, so `scenario_id` is never written into the index.
A cached re-run of the same application with the same findings reuses the existing index.

## How a question is answered

1. **Query** (`query.py`): content words, Hadoop-specific expansions ("disk" → "not enough space",
   "spill"; "network" → "NoRouteToHost", "retrying"…), hints for log level, node and container, and the
   question's intent (actions / why / timing / risk / history). A short follow-up ("why?") borrows the
   previous question's subject.
2. **Passages**: BM25 (SQLite FTS5) + embedding similarity, fused with Reciprocal Rank Fusion and
   weighted by kind and intent ("what should I do?" ranks the recommendations first).
3. **Log lines**: BM25 on the question words, BM25 on the expansions, and the evidence lines of the top
   passages, fused; warnings/errors and matching level/node/container are boosted; at most 2 lines per log
   template, so a retry storm cannot fill every slot.
4. **Past incidents**: other applications whose analysis diagnosed the **same failure type**, ranked by
   the share of warning signals they have in common. Shown when the question asks about history
   ("has this happened before?") or when over 60% of the signals match. They are labelled as comparison
   only and carry no citable ids.
5. **Advisor**: the ranked lines (then the agents' key evidence) and the passages go into the prompt.
   The passages quote log text, so they sit inside `<log_evidence>` with `<` neutralised, like the log
   lines. The server still accepts only citations of lines it handed over. Without an LLM, the template
   answers use the same ranked lines.

## Storage (shared SQLite)

Default file `data/logpulse.db`; set `LOGPULSE_DB_PATH` so every component uses the same file.
RAG only creates and touches tables named `rag_*`:

| Table | Holds |
|---|---|
| `rag_meta` | schema version |
| `rag_corpora` | one analysis: application, health, failure type, signals, embedder, counts |
| `rag_runs` | `run_id` → corpus (several runs can share one) |
| `rag_documents` / `rag_docs_fts` | passages and their full-text index |
| `rag_vectors` | one float16 embedding per passage |
| `rag_logs_fts` | full-text index over every log line, with its metadata |

WAL mode and short-lived connections, so the indexer and chat requests can use the file at the same time.

## Settings (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `RAG_ENABLED` | `true` | `false` restores the old keyword retrieval; nothing is written |
| `LOGPULSE_DB_PATH` | `data/logpulse.db` | the shared SQLite file |
| `RAG_EMBEDDER` | `auto` | `auto`: Ollama embeddings if reachable, else built-in hashing · `ollama` · `hashing` |
| `RAG_EMBED_MODEL` | `nomic-embed-text` | Ollama embedding model (`ollama pull nomic-embed-text`) |
| `RAG_OLLAMA_URL` | `OLLAMA_BASE_URL` | Ollama's OpenAI-compatible URL |
| `RAG_LINES` / `RAG_PASSAGES` | `12` / `6` | how much is retrieved per question |
| `RAG_PAST_INCIDENTS` | `true` | look for similar incidents in other applications |

`LLM_MODE=template_only` forces the hashing embedder (no model calls at all). Ollama runs locally, so
`local_only` still keeps everything on the machine.

## API (under `/api`, the frontend needs none of it: `/api/chat` already uses RAG)

| Route | Returns |
|---|---|
| `GET /rag/status` | index size and settings |
| `GET /rag/search?run_id=…&q=…` | ranked passages, log lines, past incidents and how the query was read |
| `POST /rag/reindex/{run_id}` | rebuilds one run's index |

## Integration points outside this folder

Only these, so nothing else in the pipeline changed:

* `app/main.py`: after a run's result is saved → `rag_hooks.index_after_run(...)`; mounts `rag_api.router`.
* `app/agents/advisor.py` → `chat()`: uses `rag_hooks.chat_retrieval(...)` instead of `retrieve(...)`
  (which stays as the fallback), and adds the retrieved-context block to the prompt.
* `tests/test_rag.py`: new tests.

The chat request and response are unchanged, so **the frontend needs no change**.

## When your team's SQLite tables and Kafka/Spark land

* **Agent outputs in SQLite:** `service.index_run(result, events, settings)` takes the run's findings as a dict
  in `ResultPayload` shape and the events as a DataFrame. When agents write their outputs to SQLite tables,
  add a loader that rebuilds those two from the tables and call `index_run` with them. `documents.py` does
  not care where they came from.
* **Streaming ingestion (Kafka → Spark):** `index_run` is idempotent and keyed by the findings. Call it after each
  processed batch with the batch's events; with `rebuild=True` it replaces that analysis's index.

## Design notes

* **Choice:** hybrid BM25 + embeddings over agent findings and log lines, in SQLite (FTS5), with the agents'
  evidence lines boosted. **Alternative rejected:** a separate vector database (another server to run,
  and the team already chose SQLite), and embeddings alone (they miss exact tokens such as host names and
  exception classes, which matter most in logs).
* **Choice:** past incidents matched by diagnosed failure type + shared warning signals.
  **Alternative rejected:** text similarity of root-cause explanations. They come from one template, so
  network-vs-disk explanations still scored 0.71 cosine and unrelated incidents looked alike.
* **Failure mode:** with the hashing embedder, similarity search matches word forms, not meaning; the
  Hadoop expansions cover the common gaps, and `RAG_EMBEDDER=ollama` gives real semantic embeddings.
  Any RAG error falls back to the old keyword retrieval, so chat keeps working.
* **Measured** (LogHub `Hadoop_2k` sample, 2,000 lines of `application_1445144423722_0020`; 10 hand-labelled
  questions, so a small check, not a benchmark): relevant lines in the top 6 rose from 53% (keyword
  retrieval) to 75%; distinct log patterns in the top 6 from 3.4 to 3.9. Indexing 2,000 lines takes about
  0.4 s and 20,000 lines about 2.2 s (in the background, after the run is reported complete). A question takes
  about 5–15 ms at 2,000 lines and about 60 ms at 20,000. The database grows by about 13 MB per 20,000 lines.
