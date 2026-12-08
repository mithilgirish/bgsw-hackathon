-- LogPulse store, version 2. Every statement is safe to repeat.

-- One row per distinct set of log files, so parsed lines are stored once however often they are analysed.
CREATE TABLE IF NOT EXISTS log_sets (
    log_set        TEXT PRIMARY KEY,
    application_id TEXT NOT NULL,
    events         INTEGER NOT NULL,
    created_at     REAL NOT NULL
);

-- Agent 1's output: the parsed log lines that every citation points at.
CREATE TABLE IF NOT EXISTS events (
    id             INTEGER PRIMARY KEY,
    log_set        TEXT NOT NULL REFERENCES log_sets ON DELETE CASCADE,
    event_id       TEXT NOT NULL,
    ts             TEXT NOT NULL,
    level          TEXT,
    component      TEXT,
    service        TEXT,
    node           TEXT,
    container_id   TEXT,
    template_id    INTEGER,
    template_text  TEXT,
    exception_type TEXT,
    signal         TEXT,
    message        TEXT,
    raw_line       TEXT,
    stack_trace    TEXT,
    line_no        INTEGER,
    UNIQUE (log_set, event_id)
);

-- Full-text search over the lines. Lines are never edited, so insert and delete triggers are enough.
CREATE VIRTUAL TABLE IF NOT EXISTS events_fts USING fts5(
    message, stack_trace, component, node, container_id, content='events', content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS events_added AFTER INSERT ON events BEGIN
    INSERT INTO events_fts(rowid, message, stack_trace, component, node, container_id)
    VALUES (new.id, new.message, new.stack_trace, new.component, new.node, new.container_id);
END;
CREATE TRIGGER IF NOT EXISTS events_removed AFTER DELETE ON events BEGIN
    INSERT INTO events_fts(events_fts, rowid, message, stack_trace, component, node, container_id)
    VALUES ('delete', old.id, old.message, old.stack_trace, old.component, old.node, old.container_id);
END;

-- One row per analysis. `fingerprint` names the inputs and settings; a reusable row answers the next
-- request with the same fingerprint, so nothing is computed twice.
CREATE TABLE IF NOT EXISTS runs (
    run_id               TEXT PRIMARY KEY,
    scenario_id          TEXT NOT NULL,
    application_id       TEXT NOT NULL,
    execution_mode       TEXT NOT NULL,
    fingerprint          TEXT NOT NULL,
    log_set              TEXT NOT NULL,
    state                TEXT NOT NULL CHECK (state IN ('running', 'completed', 'failed')),
    error                TEXT,
    reusable             INTEGER NOT NULL DEFAULT 0,
    explanation_pending  INTEGER NOT NULL DEFAULT 0,  -- the language model failed; ask again later
    explanation_tried_at REAL,
    result               TEXT,                        -- ResultPayload as JSON
    created_at           REAL NOT NULL,
    finished_at          REAL,
    used_at              REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS runs_reusable ON runs (fingerprint, finished_at) WHERE reusable = 1;

-- What each agent handed on, written as it finished.
CREATE TABLE IF NOT EXISTS agent_outputs (
    run_id      TEXT NOT NULL REFERENCES runs ON DELETE CASCADE,
    agent       TEXT NOT NULL,
    status      TEXT NOT NULL,
    duration_ms REAL NOT NULL,
    output      TEXT NOT NULL,
    saved_at    REAL NOT NULL,
    PRIMARY KEY (run_id, agent)
);

-- Grounding: every claim in a result, and the log lines behind it.
CREATE TABLE IF NOT EXISTS findings (
    run_id TEXT NOT NULL REFERENCES runs ON DELETE CASCADE,
    kind   TEXT NOT NULL,  -- root_cause | anomaly | prediction | recommendation | graph_node | summary
    ref    TEXT NOT NULL,
    text   TEXT NOT NULL,
    PRIMARY KEY (run_id, kind, ref)
);
CREATE TABLE IF NOT EXISTS evidence (
    run_id   TEXT NOT NULL,
    kind     TEXT NOT NULL,
    ref      TEXT NOT NULL,
    event_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    PRIMARY KEY (run_id, kind, ref, event_id),
    FOREIGN KEY (run_id, kind, ref) REFERENCES findings ON DELETE CASCADE
);

-- Append-only audit of what a person approved or dismissed. Deliberately outlives its run.
CREATE TABLE IF NOT EXISTS decisions (
    id                INTEGER PRIMARY KEY,
    run_id            TEXT NOT NULL,
    recommendation_id TEXT NOT NULL,
    decision          TEXT NOT NULL,
    decided_at        REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS decisions_by_run ON decisions (run_id);

CREATE TABLE IF NOT EXISTS chat_turns (
    id         INTEGER PRIMARY KEY,
    run_id     TEXT NOT NULL REFERENCES runs ON DELETE CASCADE,
    question   TEXT NOT NULL,
    answer     TEXT NOT NULL,
    provider   TEXT NOT NULL,
    citations  TEXT NOT NULL,
    created_at REAL NOT NULL
);

-- Messages the API's own Kafka consumer received. Only written when a broker is running.
CREATE TABLE IF NOT EXISTS kafka_inbox (
    id          INTEGER PRIMARY KEY,
    topic       TEXT NOT NULL,
    run_id      TEXT NOT NULL,
    payload     TEXT NOT NULL,
    received_at REAL NOT NULL
);

-- For retrieval later. The vectors themselves live in one sqlite-vec table per size, made when first used.
CREATE TABLE IF NOT EXISTS vector_items (
    id    INTEGER PRIMARY KEY,
    model TEXT NOT NULL,
    dim   INTEGER NOT NULL,
    kind  TEXT NOT NULL,
    scope TEXT NOT NULL,  -- a run_id or log_set (removed with it), or any other label (kept)
    ref   TEXT NOT NULL,
    text  TEXT NOT NULL,
    UNIQUE (model, kind, scope, ref)
);
