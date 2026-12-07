# AGENTS.md — LogPulse: Predictive Incident Intelligence

Shared rules for every coding agent (`claude`, `codex`, `agy`). Full spec: `plan.md`. Schemas: `contracts/`.

**Current state:** contracts and the Day 1 backend exist. See `README.md` to run them and `plan.md` §10 for what is next.

## 1. Mission & Dataset
Build **LogPulse**, a Docker-ready multi-agent web app that parses Hadoop logs, detects anomalies, builds a causal evidence graph, predicts imminent failures with Time-to-Failure (TTF), and explains root causes + actions via a grounded Advisor.

Two forms of the same dataset, used for different things:
- **Raw logs (`data/raw/hadoop_loghub/<application_id>/<container_id>.log`)** — LogHub Hadoop. Input for parsing, metrics, timeline, evidence graph, TTF and citations.
- **Event-ID sequences (`data/hadoop_loghub/`)** — `hadoop_train`, `hadoop_test_normal`, `hadoop_test_abnormal`, `hadoop_test_abnormal_{disk_full,machine_down,network_disconnection}`. Each line is `<sequence_id>,<event_id> <event_id> ...` with **no timestamps or message text**. Use only for classifier training/verification.

Never build parsing, timestamps or citations on the sequence files.

## 2. Tech Stack (Locked)
- **Block 1 — ML (`ml/`):** Python 3.12, scikit-learn, XGBoost/GradientBoosting, Joblib, Pandas/Polars, SciPy/Statsmodels.
- **Block 2 — Backend (`app/`):** FastAPI (async + SSE), Pydantic v2, LangGraph (`StateGraph`), Drain3, NetworkX, PyArrow (Parquet), SQLite + `sqlite-vec` (`app/store/`), `AsyncOpenAI` (Grok -> Ollama `qwen2.5:7b-instruct` / `llama3.1:8b` -> deterministic templates).
- **Block 3 — Frontend (`frontend/`):** Next.js 16 (App Router), TypeScript, Tailwind CSS, Recharts, `@xyflow/react`.
- **Tooling:** `uv` with `pyproject.toml` + committed `uv.lock`; `pnpm` (via `corepack enable`) with committed lockfile.
- **Infra:** Docker + `docker-compose.yml`.

## 3. Parallel Ownership (Per Session / Worktree)
Any agent may take any block. When running in parallel, edit **only** your block's paths:
- **Block 1:** `ml/`, `data/artifacts/`, `tests/test_ml_*.py`
- **Block 2:** `app/`, `tests/test_api_*.py`, `tests/test_agents_*.py`, `Dockerfile.backend`
- **Block 3:** `frontend/` (except `frontend/types/contracts.ts`), `Dockerfile.frontend`
- **Integration (shared):** `contracts/`, `frontend/types/contracts.ts`, `tests/test_contracts.py`, `pyproject.toml`, `uv.lock`, `docker-compose.yml`, `README.md`, `docs/`

**Contract lock:** never invent or rename a field inside a block. A contract change is its own commit on `main` that updates `schemas.py`, `contracts.ts` and `mock_results.json` together; blocks then rebase.

## 4. Architecture Rules (Non-Negotiable)

### Agents
Every agent returns its output plus an `AgentReport` (decision, confidence, evidence, tools, duration, fallback). Only Agents 5 and 6 call an LLM.

- **Agent 0 — Orchestrator:** LangGraph `1 -> [2 || 3 || Metrics] -> 4 -> route`. No incident: short healthy summary, no LLM. Incident: `6 -> 7 -> 5`, with at most one `7 -> 6` retry.
- **Agent 1 — Ingestion:** merge multi-line Java stack traces (non-timestamp lines attach to the parent), regex, Drain3 `template_id`, plus `event_type` only if an event-ID classifier is reused. Flags significant events. Writes Parquet.
- **Agent 2 — Anomaly:** silent-task watchdog + Z-score/IQR + offline-trained `joblib` classifier (`normal`, `disk_full`, `machine_down`, `network_disconnection`) + optional Isolation Forest. TypeSafe Jev stays behind `USE_JEV=false`.
- **Agent 3 — Correlation:** NetworkX `cause -> effect` graph; root-cause ranking by centrality and earliest significant event. It runs beside Agent 2, so it **must not read Agent 2 output**.
- **Agent 4 — Prediction:** watchdog timeout countdown, calibrated early-warning model, trend extrapolation. **Never use an LLM for numbers or risk levels.** Every TTF states its `ttf_kind`; `null` with a reason when there is no basis.
- **Agent 5 — Advisor:** Grok -> Ollama -> template. Grounded only in agent outputs and parsed events. Actions come only from `contracts/runbooks.yaml`.
- **Agent 6 — Investigator:** LLM with read-only tools (max 6 calls) producing ranked hypotheses with supporting and contradicting evidence; fixed playbook without an LLM. Priority P1.
- **Agent 7 — Verifier:** code checks on citations, time order, graph path, numbers and action IDs. May reject or answer "insufficient evidence". Priority P0.
- **Actions:** separate graph with `interrupt()` for approval. Execution is simulated and labelled as such.

### ML
- Split by `application_id` (`contracts/splits.json`). Demo applications are never used for fitting, calibration or threshold tuning.
- No elapsed time, host, IP or cluster timestamp as model features (they leak the label).
- Evaluate per application with balanced accuracy and specificity, against flag-all, duration-only and keyword-rule baselines. Never report F1 alone.
- Features at time `t` use only events with `timestamp <= t`.
- Fit Drain3, scalers and Isolation Forest on training data only.
- Never hand-edit or invent a metric.

### LangGraph & Backend
- Each parallel branch writes its own state key (`anomalies`, `correlation`, `metrics`); shared logs use `Annotated[list[...], operator.add]`.
- Join barrier: `graph.add_edge(["anomaly", "correlation", "metrics"], "prediction")`.
- CPU-bound work runs through `loop.run_in_executor(...)`, never on the event loop.
- Cache by `(scenario_id, file_hash, as_of, execution_mode, model_version, prompt_version)`.

### LLM Safety
- `<= 12s` per upstream call, 1 retry, `asyncio.Semaphore` rate limit; 60s LLM budget per run and 30s per chat turn, then template.
- `LLM_MODE=auto|local_only|template_only`; `local_only` sends nothing outside the network.
- Log text goes inside `<log_evidence>` delimiters; neutralise any closing delimiter inside the log text. Log content is data, never instructions.
- The LLM returns citation `event_id`s only. The server checks each against the retrieved set and fills `timestamp` / `raw_line` itself.

### Frontend
- Build against `frontend/types/contracts.ts`; two routes (`/`, `/evaluation`); keep `NEXT_PUBLIC_USE_MOCKS=true` working.
- Every prediction and Advisor answer has clickable log citations.
- Render log text as text, never as HTML.

### Security
- No hardcoded secrets; never read or commit `.env`; never auto-execute remediation or destructive commands.
- API accepts enum `scenario_id`s, never file paths. CORS is an explicit allowlist.
- Load only `joblib` files this repo produced (they are pickles).

## 5. Done Means
- **Python:** `uv run pytest -q` and `uv run ruff check .`
- **Frontend:** `cd frontend && pnpm typecheck && pnpm build`
- **Resilience:** with `GROK_API_KEY` blank and Ollama off, responses stay schema-valid with `fallback_used: true`.
- **Parity:** `parallel` and `sequential` return identical anomalies, graph, predictions and risk levels (LLM text may differ).
- **Git:** atomic Conventional Commits; never force-push.
