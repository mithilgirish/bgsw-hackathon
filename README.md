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

Ask Advisor's retrieval index ([`app/RAG`](app/RAG/README.md), tables `rag_*`) is kept in the same file, so there is
one database.

## Live logs from a Hadoop node

A Hadoop node (set up in `infra/hadoop`) can send its container logs to this machine while jobs run. LogPulse checks
them every 30 s and runs the agents only when the check finds something, then shows an alert on the dashboard.

1. In `.env` on this machine, set `LIVE_LISTEN=0.0.0.0:8100` and a long random `LIVE_TOKEN`
   (`python -c "import secrets; print(secrets.token_urlsafe(32))"`). Restart the backend.
2. Let only the node reach port 8100, e.g. `sudo ufw allow from <node-ip> to any port 8100 proto tcp`.
   That port serves nothing but `POST /api/live/ingest`; the rest of the API stays on `127.0.0.1`.
3. Point the node's sender at `http://<this-machine-ip>:8100` with the same token.

Without a cluster, replay a dataset job through the same route (recorded 2015 logs, so call it a replay):

```bash
uv run python -m scripts.live_replay --speed 20                                     # disk full
uv run python -m scripts.live_replay --application application_1445182159119_0012   # normal: no alert
```

The check is rules only: a High-severity fault signature, a task silent for 120 s, or a problem burst in two
consecutive windows. A job that alerted is analysed again as more lines arrive (at most every 120 s), because an
analysis of a growing log can name the wrong failure type. The **Detection** switch in the dashboard's live bar pauses the check
(and so the alerts) without stopping delivery; switching it back on checks everything received at once. Alerts are kept in memory, so a restart clears them; the
analyses they started are saved like any other. Set `KAFKA_AUTOSTART=false` and `AGENT_EXECUTOR=thread` to save
about 2 GB of memory on a small machine.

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
