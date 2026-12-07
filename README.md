# LogPulse – Predictive Incident Intelligence

Multi-agent analysis of Hadoop logs: anomalies, early warnings and evidence. Design: [`plan.md`](plan.md).

## Run the backend

```bash
# 1. Data (not committed)
mkdir -p data/raw/hadoop_loghub
curl -L -o data/raw/Hadoop.tar.gz https://zenodo.org/record/3227177/files/Hadoop.tar.gz
tar -xzf data/raw/Hadoop.tar.gz -C data/raw/hadoop_loghub

# 2. Dependencies and normal-run baseline
uv sync
uv run python -m ml.build_baseline

# 3. API on http://localhost:8000 (single worker: run state is in memory)
uv run uvicorn app.main:app --port 8000
```

## Checks

```bash
uv run pytest -q
uv run ruff check .
```

## Status

Built: parser, silent-task watchdog, anomaly detection, metrics, findings, REST + SSE API.
Not built yet: correlation graph, prediction, recommendations, advisor chat, Docker.

The silent-task watchdog flags a running task that stops reporting progress. It detects a problem
before Hadoop reports it; it does not foresee a fault that has not happened.
