# LogPulse – Predictive Incident Intelligence

Multi-agent analysis of Hadoop logs with LangGraph: anomalies, early warnings, an evidence graph, predictions and an
Advisor that cites log lines. Design: [`plan.md`](plan.md) · decisions and measurements: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Run it

Needs Python 3.12 via [uv](https://docs.astral.sh/uv/) and Node 22. From the repository root:

```bash
./scripts/start.sh        # installs, downloads the data once, builds, and serves http://localhost:3000
```

The first start needs internet. Ctrl+C stops both servers. Other ports: `PORT=3100 API_PORT=8100 ./scripts/start.sh`.

### With Docker

```bash
docker compose up --build   # http://localhost:3000
```

The build downloads PyTorch and needs a few GB of free memory. **The images have not been built and tested yet.**

### While developing (two terminals)

```bash
uv sync --extra cursor && uv run python -m scripts.setup_data && uv run python -m app.ml.evaluate_all   # once
uv run uvicorn app.main:app --port 8000

cd frontend && npm ci && npm run dev
```

The browser talks only to the frontend, which forwards `/api` to the backend
([other setups, including sample data](frontend/lib/logpulse/README.md)). Both listen on `127.0.0.1` only,
because there is no authentication.

LLM settings are optional; see [`.env.example`](.env.example). Without a working one the Advisor answers from
templates, and the dashboard says why. `LLM_MODE=local_only` keeps log lines on the machine.

## Agents

| Agent | Does |
| --- | --- |
| 0 Orchestrator | LangGraph fan-out and join, timeouts, fallbacks, caching |
| 1 Ingestion | Parses logs and stack traces into events |
| 2 Anomaly | Silent-task watchdog, DeepLog and other trained detectors, statistics |
| 3 Correlation | Timeline, evidence graph with service dependencies, root-cause candidate |
| 4 Prediction | Risk levels, early warnings, time to failure (never an LLM) |
| 5 Advisor | Explanations, actions from a fixed playbook, chat with citations |

## Saved analyses

Each analysis is computed once and kept in SQLite (`data/db/logpulse.db`) with the parsed log lines, every agent's
output, the lines behind each finding, chat and approve/dismiss decisions. Asking for the same one again returns it
without running an agent, until the logs, models or settings change; **Run analysis** always computes afresh. The
100 most recently used are kept. The browser also keeps what it has seen, so an unchanged result is not downloaded
again and can still be read with the backend off.

For retrieval later, [`app/store`](app/store/store.py) already searches log lines by words (`search_events`), returns
the lines behind a finding (`evidence_for`) and stores and searches vectors (`add_vectors`, `search_vectors`, using
[sqlite-vec](https://github.com/asg017/sqlite-vec)). Nothing creates embeddings yet.

## What it does and does not claim

- It can **warn early**. The failure type is **diagnosed from the complete log**, not predicted at the warning.
- Time to failure is often unavailable. After a silent-task warning it counts down to Hadoop's own timeout.
- Approving an action only records the decision. Nothing is executed.
- Not production features yet: authentication (keep the API on localhost) and a Verifier agent.

## Checks

```bash
uv run pytest -q && uv run ruff check .
cd frontend && npm run typecheck && npm run lint && npm run build
```

After changing `contracts/schemas.py`: `uv run python -m scripts.export_contracts && (cd frontend && npm run sync:contracts)`.
