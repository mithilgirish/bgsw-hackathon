# LogPulse – Predictive Incident Intelligence (`plan.md`)

Engineering blueprint for three parallel blocks: **ML**, **Backend & Agents**, **Frontend**. Agent rules: `AGENTS.md`. Research and sources behind the design choices: Appendix A.

**Current state:** contracts and the Day 1 backend are built (parser, watchdog, anomalies, metrics, findings, API). `README.md` has the run commands.

---

## 1. Goal

A Docker-ready multi-agent web app that parses historical Hadoop cluster logs, detects early anomalies, correlates cross-container failure cascades into a root-cause evidence graph, predicts imminent failures with Time-to-Failure (TTF), and explains root causes plus preventive actions through a grounded Advisor.

**Pitch:** *LogPulse notices a task has gone silent minutes before Hadoop reports it, shows the evidence, checks its own explanation, and waits for a human to approve the fix.*

### 1.1 What Should Make It Win

| Differentiator | What the judge sees |
| --- | --- |
| **Silent-task watchdog** (§5.2) | A countdown that starts before the platform itself raises an error |
| **Verified agents** (§4.4) | Every claim is checked by code; unsupported ones are rejected on screen; the system can answer "insufficient evidence" |
| **Honest evaluation** (§13) | We show why F1 misleads on this dataset and beat simple baselines, or say that we did not |
| **Alert compression** (§5.8) | Thousands of log lines become one incident with one recommended action |

### 1.2 Built for Bosch

| Bosch concern | Design answer |
| --- | --- |
| Bosch's AI code of ethics: humans arbitrate AI decisions that affect people; AI products safe, robust, explainable | Human-in-command approval gate, nothing auto-executes, cited explanations, audit log |
| Confidential engineering logs | `LLM_MODE=local_only`: Ollama or templates, no log line leaves the network |
| Agentic AI on the shop floor | Same monitor → explain → approve → act loop, applied to the software that runs operations |
| Many log sources (plant IT, embedded, vehicle) | `LogSourceAdapter` interface: only Hadoop is built; other sources are a next step |
| Quality process | Draft incident report in 8D style (§5.9) |

Say what is built and what is only an interface. Models trained on Hadoop do not transfer to other sources.

### 1.3 Problem-Statement Traceability

| Requirement | Where it is delivered | Tier |
| --- | --- | --- |
| Explore formats, schemas, sources, time ranges | Agent 1 `DatasetProfile`; profile card | P0 |
| Clean, parse, normalise | Agent 1 → Parquet | P0 |
| Extract errors, warnings, restarts, failures | Agent 1 `significant_events` | P0 |
| Operational metrics and trends | Metrics worker (§5.4) | P0 |
| Anomaly detection, separating normal fluctuation | Agent 2: baselines, persistence rule, specificity on normal runs | P0 |
| Correlation, enrichment, dependencies | Agent 3 + `service_topology.json` | P0 |
| Event timeline and evidence graph | `Timeline.tsx`, React Flow | P0 |
| Failure prediction, TTF, High/Medium/Low | Agent 4 | P0 |
| Remediation with impact and recovery time | Runbook catalog (§5.6) | P0 |
| Advisor ("Why…?", "What should I do?") | Agent 5 `/chat` | P0 |
| 3–5+ agents on LangGraph | Orchestrator + 7 agents | P0 |
| Dashboard and Docker deployment | `/` Control Tower; `docker compose up` | P0 |
| LLMs and agentic reasoning (stretch) | Agent 6 Investigator with tools | P1 |
| Natural-language log querying (stretch) | `LogQuery` tool (§5.7) | P1 |
| Trend forecasting (stretch) | TTF (Agent 4) and error-rate forecast chart | P1 |
| Short presentation (≤ 5 minutes) | Slides and demo (§14) | P0 |

---

## 2. Data

**Selected dataset: Hadoop (LogHub)**, from the two sources the hackathon lists: [logpai/loghub](https://github.com/logpai/loghub) and [ait-aecid/anomaly-detection-log-datasets](https://github.com/ait-aecid/anomaly-detection-log-datasets).

Why Hadoop: it has normal and abnormal periods, timestamps, component names, errors and warnings, and three labelled failure scenarios. It has no CPU, memory or response-time series, which the guidelines ask for "if available".

### 2.1 Two Representations

| Path | Content | Used for |
| --- | --- | --- |
| `data/raw/hadoop_loghub/` | Raw LogHub Hadoop logs, one folder per application, one file per container, plus `abnormal_label.txt` | Everything: parsing, metrics, timeline, graph, TTF, citations, all models |
| `data/hadoop_loghub/` | Six preprocessed files, each line `<sequence_id>,<event_id> ...` | Cross-checking an existing classifier only |

The six files come from `ait-aecid/anomaly-detection-log-datasets` and carry **no timestamps, levels or messages**.

Raw logs (about 2.5 MB compressed, 49 MB unpacked): `https://zenodo.org/record/3227177/files/Hadoop.tar.gz`.

### 2.2 Measured Facts (raw logs, December 2026)
* **55 applications:** 11 normal, 28 machine down, 9 disk full, 7 network disconnection. Two job types (WordCount, PageRank). 978 container logs.
* **394,310 lines, 54% of them continuation lines** (stack traces). Multi-line merging is essential.
* **Line format:** `2015-10-17 15:37:56,547 INFO [main] org.apache.hadoop.mapreduce.v2.app.MRAppMaster: <message>`. Parent-line regex: `^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3}) (\w+) \[(.*?)\] (\S+?): (.*)$`; any other line belongs to the previous event.
* **Trivial baselines to beat:** "flag everything" scores F1 0.89 and keeps 0 of 11 normal runs; "runs longer than 819s" catches 30 of 44 failures with no false alarm (threshold chosen in-sample).
* **Windows cluster wording:** disk errors read `There is not enough space on the disk`, not `No space left on device`.
* **Few warnings before failure** in most runs, so error-rate extrapolation alone cannot give TTF.
* **Failed runs last much longer** than normal ones. A model can "detect failure" from length or volume alone.
* One network-disconnection application has no application-master log; handle that case.

### 2.3 Limits (state these in the demo)
* Tiny sample: grouped cross-validation by `application_id`, report spread, not one number.
* No documented fault-injection time. "Onset" is a proxy: the first match of a per-class signature in `contracts/onset_rules.json`, and some runs have none.
* Each failure type was largely run in batches, so host names, IPs and cluster timestamps can leak the label. **Exclude them from model features.**
* The preprocessed Hadoop sequences are a poor benchmark: their authors' review advises against it (Appendix A).
* No CPU, memory or latency time series.

---

## 3. Tech Stack

| Layer | Technology |
| --- | --- |
| Frontend | Next.js 16 (App Router), TypeScript, Tailwind CSS, Recharts, `@xyflow/react` |
| Backend API | Python 3.12, FastAPI, Uvicorn, Pydantic v2, SSE |
| Orchestration | LangGraph `StateGraph` + `asyncio`; SQLite checkpointer for the action graph |
| Queue | Apache Kafka 7.5 and ZooKeeper, started by the API process (`infra/kafka-compose.yml`) |
| Grounding store | `sqlite_store/pipeline.db`: parsed events, each agent's hand-off, and the Advisor retrieval index |
| Retrieval | `app/RAG`: hybrid BM25 + embeddings over that store, used by Ask Advisor |
| Parsing & graph | Regex, Drain3, Polars/Pandas, NetworkX, PyArrow |
| ML | scikit-learn, XGBoost/GradientBoosting, Joblib, SciPy/Statsmodels |
| LLM | Grok (`AsyncOpenAI`, `base_url` from env) → Ollama → deterministic templates |
| Deployment | Docker + `docker-compose.yml` |

---

## 4. Agentic Architecture

### 4.1 What Makes Something an Agent Here
Each agent has one responsibility, typed input and output, its own tools, and makes a **decision** it reports:

```text
AgentReport = { agent, status, decision, confidence, evidence_ids[], tools_used[],
                duration_ms, fallback_used, handoff_note }
```

The reports form a visible **agent trace**. Only Agents 5 and 6 use an LLM. Detection, numbers and checks are code, on purpose.

| # | Agent | Decides | Powered by | Tier |
| --- | --- | --- | --- | --- |
| 0 | Orchestrator | Which path to take | LangGraph conditional edges | P0 |
| 1 | Ingestion | What the data is and which events matter | Regex, template table, Drain3 | P0 |
| 2 | Anomaly (incl. watchdog) | What is abnormal, and which failure type | Statistics, watchdog, classifier | P0 |
| 3 | Correlation | Likely propagation and root-cause candidates | NetworkX, topology | P0 |
| 4 | Prediction | Probability, TTF, risk, or no prediction | Calibrated model, countdown, trend | P0 |
| 5 | Advisor | What to tell the operator and which runbook | LLM → template | P0 |
| 6 | Investigator | Which evidence to pull next; ranked hypotheses | LLM with read-only tools → fixed playbook | P1 |
| 7 | Verifier | Accept, send back, or abstain | Code checks | P0 |

The metrics worker is a deterministic node, not counted as an agent.

Use the organisers' names when presenting: **Log Analysis Agent** = Agents 1 and 2; **Correlation Agent** = 3; **Prediction Agent** = 4; **Recommendation & Advisor Agent** = 5.

**Key events** Agent 1 extracts: errors, warnings, restarts, failures, timeouts and slow requests (for example `Slow ReadProcessor read fields took ...`).

**Each anomaly carries evidence:** `{ id, kind, component, window_start, window_end, observed, baseline, severity, event_ids[] }`, shown with log snippets.

### 4.2 Flow

```text
Agent 1
  └─> [ Agent 2 || Agent 3 || Metrics ]        parallel; all read only Agent 1 output
        └─> Agent 4                            join barrier
              └─> Orchestrator routes:
                    no incident ──────────────> short "healthy" summary (no LLM call)
                    incident ──> Agent 6 ──> Agent 7 ──┬─ pass ──> Agent 5
                                    ▲                  ├─ fail, first time ──> back to Agent 6
                                    └──────────────────┘ fail again ──> "insufficient evidence"
```
Until Agent 6 exists, Agent 4 hands straight to Agent 7 and 5 with the graph's top candidates.

Parsing detail: files may be parsed in parallel, but a Drain3 miner is stateful. Fit once, freeze, and match only at run time.

### 4.3 Agent 6 — Investigator
Deterministic agents first produce compact **evidence cards**. The Investigator reads them and may call:
`search_logs(LogQuery)`, `get_container_timeline(id)`, `get_graph_neighbors(node)`, `compare_to_baseline(metric, window)`, `get_runbooks(failure_type)`.

* All tools read-only. Maximum 6 calls.
* Output: up to 3 `Hypothesis = { cause, supporting_event_ids[], contradicting_event_ids[], confidence }`.
* Without an LLM, a fixed playbook calls the same tools in order, so the trace still works.

### 4.4 Agent 7 — Verifier
1. Every cited `event_id` exists and was actually retrieved.
2. The claimed cause is not later than its symptom.
3. A graph path links cause to symptom (guards against naming a symptom as the cause).
4. Numbers in the text match Agent 4's values.
5. The `action_id` is in the catalog and applies to that failure type.
6. For chat answers, checks 1, 4 and 5 apply.

Failures are shown in the trace. Checking is done in code because prompting alone does not reliably stop an LLM misreading evidence.

### 4.5 Action Graph (Human-in-Command)
A separate small graph, so analysis never blocks: `propose → interrupt() → approve/dismiss → dry-run → verify step → audit record`. "Execution" is **simulated and labelled as such**.

### 4.6 Replay
`POST /run` accepts `as_of`; the pipeline sees only events up to that instant, and the watchdog treats it as "now". Demo: stop before Hadoop reports the failure, show the countdown, then reveal what the logs said next. All statistics must be causal.

Be precise: the fault has already been injected. The claim is **detection before the platform reports it**, not foreseeing a fault that has not happened.

### 4.7 Speed-up Measurement
`speedup_x = sequential wall-clock / parallel wall-clock` from two uncached runs. Show nothing until both exist. Python threads share the GIL; try processes for heavy branches and report what is measured.

### 4.8 LLM Policy
* Chain: Grok → Ollama → template. `<= 12s` per call, 1 retry on timeout/429/5xx, 60s total LLM budget per run, 30s per chat turn.
* `LLM_MODE=auto|local_only|template_only`.
* Warm Ollama at startup; a 7B model on CPU may time out, so templates must read well.
* Record tokens and latency per call for `/evaluation`.
* Jev: optional pre-filter behind `USE_JEV=false`. Build last or not at all.

---

## 5. Domain Design

### 5.1 Windows and Features
* `feature_spec.json` defaults: 30s windows, 10s stride; tune on training applications only.
* `error_count`, `warn_count`, `error_rate_delta`, `unique_templates`, `new_template_count`, `retry_count`, `timeout_count`, `log_volume`, `silent_tasks`, `max_silence_s`, event-type counts.
* No elapsed time, host, IP or cluster timestamp as features (§2.3).

### 5.2 Silent-Task Watchdog
The application master logs progress for every running task attempt. The watchdog tracks `silence = now - last progress` for attempts in `RUNNING`.

**Algorithm** (`ml/watchdog.py`):
1. The application-master log is the container whose log contains `Created MRAppMaster`. If there is none, report the watchdog as unavailable.
2. Replay its events in time order, keeping `attempt_id -> last_seen` for running attempts.
3. `<attempt> TaskAttempt Transitioned from X to RUNNING` adds the attempt.
4. `Progress of TaskAttempt <attempt> is : p` updates `last_seen`.
5. Leaving `RUNNING`, or entering a `FAIL*`, `KILL*` or `SUCCESS*` state, removes it. If a newer application master starts, the old one is judged only up to that moment.
6. Before applying each event (and at `as_of`), alarm for any attempt with `now - last_seen` above the threshold; the alarm time is `last_seen + threshold`.

For the lead-time figures, "Hadoop's own report" was the first master-log message matching `Timed out after|FSError|not enough space on the disk|Could not contact RM|ERROR IN CONTACTING RM|NoRouteToHost|unusable node|lost node|to FAIL`. This is a rough proxy; refine it in `onset_rules.json`.

In normal runs the gap between progress updates had a median of 3s, a 99th percentile of 12s and a maximum of 58s.

Exploratory result (all runs, no hold-out; thresholds compared side by side):

| Silence | Normal runs alarmed | Machine down | Network | Disk full | Alarm came before Hadoop's own report |
| --- | --- | --- | --- | --- | --- |
| 30s | 2 of 11 | 25 of 28 | 6 of 6 | 7 of 9 | 19 of 24, median 224s earlier |
| 60s | 0 of 11 | 16 of 28 | 4 of 6 | 2 of 9 | 7 of 15, median 563s earlier |

* Starting rule: `>= 30s` Medium, `>= 60s` High. Block 1 re-tunes on training applications and re-measures on held-out ones.
* Normal runs are shorter, so also report false alarms **per hour**.
* Silence detects a symptom; the failure type still comes from the classifier and evidence.

### 5.3 TTF and Risk

| `ttf_kind` | Meaning | When |
| --- | --- | --- |
| `timeout_countdown` | `task_timeout - silence`: time until Hadoop declares the task timed out (default 600s, matching `Timed out after 600 secs` in the logs) | Watchdog alarm |
| `trend_extrapolation` | Time until the error rate reaches a threshold from training runs, with `ttf_low`/`ttf_high` | Rising, well-fitted trend |
| `none` | No estimate, with `ttf_reason` | Otherwise |

A countdown is not "time until the job fails"; label it exactly.

* Early-warning model: label `1` if onset falls within the next N windows; drop windows at or after onset; exclude the onset signature from features; `CalibratedClassifierCV` (sigmoid) with grouped folds. Keep it only if it beats the watchdog and rules.
* Risk is the higher of watchdog level and model level (**High** `p >= 0.7`, **Medium** `p >= 0.4`). Thresholds live in config.

### 5.4 Metrics and Honest Availability
Every series carries `source: "direct" | "log_derived" | "unavailable"`.

| Metric | Source |
| --- | --- |
| Log volume, error rate, warning rate | direct |
| Request proxy: task attempts, container launches, RPC calls | log_derived |
| Latency proxy: task duration, progress-update gaps | log_derived |
| CPU %, memory % | unavailable (unless a line reports it) |

"Why is CPU high?" is answered with: CPU utilisation is not in these logs, followed by the related evidence that is.

### 5.5 Correlation
* `service_topology.json`: MRAppMaster, ResourceManager, NodeManager, map/reduce containers, shuffle, HDFS client/DataNode.
* Edges carry `relation`, `confidence`, `evidence_event_ids`; require time order plus a shared node/container or a topology link.
* Label results "likely root cause".

### 5.6 Runbook Catalog (`contracts/runbooks.yaml`)
`action_id`, `applies_to`, `platform`, `steps`, `action_risk`, `expected_impact`, `recovery_time_estimate_min`, `verify_step`, `requires_approval`.

| Failure | Example actions |
| --- | --- |
| `disk_full` | Clear shuffle spill/old logs; add capacity; exclude the node |
| `machine_down` | Exclude node; restart NodeManager; reschedule tasks; scale out |
| `network_disconnection` | Check interface/switch and DNS; restart affected service; drain to healthy nodes |

The LLM selects and explains; it cannot write commands. Steps must suit Windows hosts. Recovery times are labelled estimates.

### 5.7 Natural-Language Log Querying
Question → typed `LogQuery` (`level`, `component`, `host_node`, `container_id`, `time_from`, `time_to`, `text`, `limit`) → validated → run over Parquet by code. No generated SQL or Python. Keyword parser as fallback.

### 5.8 Incident Compression
Group related anomalies by graph component and time into one `Incident`. Show `raw_lines → significant_events → incidents → actions`, computed per run.

### 5.9 Incident Report
Markdown export, 8D-style draft: problem description, containment, likely root cause with evidence, corrective and preventive actions. Fields only a human knows stay blank. Marked "AI draft, needs review".

---

## 6. Storage & Artifacts

No separate database server. SQLite files and a local Kafka broker are started with the API.

* **Parsed logs** `data/processed/{hash}.parquet`: `event_id`, `timestamp`, `level`, `component`, `host_node`, `app_id`, `container_id`, `event_type`, `template_id`, `template_text`, `parameters`, `exception_type`, `error_code` (exception class or exit code, else null), `resource` (host, disk path or block named in the line, else null), `is_significant`, `raw_message`, `source_file`, `line_no`.
* **Run context** (enrichment): `service`, `job_type` (WordCount/PageRank), `environment` (five-machine lab cluster on Windows), `version` (`unknown` unless logged), `depends_on` (from the topology). The failure label is never a pipeline input.
* **`data/artifacts/`:** `agent2_classifier.joblib`, `agent2_isoforest.joblib` (optional), `agent4_early_warning.joblib`, `drain3_state.bin`, `evaluation_report.json`, `manifest.json` (versions, sha256, split, library versions).
* **SQLite** `data/db/logpulse.db`: results, parsed events with full-text search, agent traces, evidence links, chat history, vectors (`sqlite-vec`), append-only decision audit. Action-graph checkpoints join it when that graph exists. This is the API cache.
* **SQLite** `sqlite_store/pipeline.db`: the grounding journal. Agent 1's parsed lines and every later agent's output are written here as each stage finishes, so a citation can be traced to a stored row. The Advisor's retrieval tables (`rag_*`) live in the same file.
* **Kafka** topics `logpulse.parsed` and `logpulse.agents`: a queue copy of each hand-off. ZooKeeper and the broker are started in the background when the API starts (`python app.py` or `uvicorn app.main:app`). The website does not wait for them. If they are already listening on port 9092, startup does nothing. If Docker or the broker is down, the analysis still completes and the SQLite journal is kept. A consumer in the API process records received messages in `kafka_inbox`.

### 6.1 Ask Advisor (RAG)

The dashboard chat calls `POST /api/chat`. That loads the run, retrieves passages and log lines from `sqlite_store/pipeline.db` (BM25 over agent findings and parsed lines, plus hashing or Ollama embeddings), and only then asks the language model. The model may cite only lines the server retrieved. If retrieval fails, chat falls back to the keyword search over the in-memory event table. `RAG_ENABLED=false` turns retrieval off.

Past analyses in the same database can be mentioned when the question is about history. They are labelled as comparison, not as evidence for this run.

### 6.2 Why PySpark is not in the pipeline

The raw Hadoop set is one batch of about 394,000 lines on one machine. Agent 1 already parses that batch into rows with stable `event_id`s, and every citation depends on those rows. A Spark job would repeat that work, require a second runtime, and would not change the agent interfaces. Spark is not started. If a later source is large enough that one process cannot parse it, the Kafka topic `logpulse.parsed` is the place a batch worker would publish into; the agents would keep reading the SQLite journal.

---

## 7. API Contract

Under `/api`, with root aliases for `/run`, `/status`, `/results`, `/chat`.

```text
GET  /health      -> { status, models_loaded, stub_models, llm_mode, llm_provider,
                       ollama_available, use_jev }
GET  /scenarios   -> [{ id: "normal"|"disk_full"|"machine_down"|"network_disconnection",
                        label, description, application_id, time_range, onset_at|null }]
POST /run         <- { scenario_id, execution_mode: "parallel"|"sequential", as_of?, force? }
                  -> 202 { run_id, cached }
GET  /status/{id} -> SSE (+ polling JSON): { run_id, agent, state: "queued"|"running"|"done"|
                       "skipped"|"fallback"|"rejected"|"failed", duration_ms|null,
                       message, timestamp }
GET  /results/{id}-> { summary, profile, findings{ key_patterns[], top_anomalies[],
                       affected_components[], early_signals[] },
                       compression{ raw_lines, significant_events, incidents,
                       actions }, timings{ per_agent, sequential_ms|null, parallel_ms|null,
                       speedup_x|null }, metrics_series[{ name, source, points }], timeline[],
                       anomalies[], incidents[], evidence_graph{ nodes, edges, root_cause_node },
                       predictions[], hypotheses[], verification{ verdict:
                       "verified"|"insufficient_evidence"|"not_applicable", checks[] },
                       recommendations[], advisor_summary, agent_trace[AgentReport],
                       fallback_used }
Prediction        =  { id, target, failure_type|"unknown", probability|null,
                       risk: "High"|"Medium"|"Low", ttf_seconds|null, ttf_low|null,
                       ttf_high|null, ttf_kind: "timeout_countdown"|"trend_extrapolation"|"none",
                       ttf_reason, explanation, citations[] }
Recommendation    =  { id, prediction_id, action_id, priority, title, rationale, expected_impact,
                       recovery_time_estimate_min|null, requires_approval,
                       confidence: "High"|"Medium"|"Low" (computed in code from the verifier
                       verdict and the number of independent signals, never by the LLM),
                       status: "proposed"|"approved"|"dismissed"|"simulated", citations[] }
POST /chat        <- { run_id, message, history }
                  -> { answer, citations[{ event_id, timestamp, level, raw_line }],
                       verified, provider_used, fallback_used, latency_ms }
POST /recommendations/{id}/decision <- { run_id, decision: "approved"|"dismissed", note? }
GET  /incidents/{run_id}/report     -> text/markdown
GET  /evaluation  -> evaluation_report.json + runtime and LLM cost logs
```

Errors: `{ error: { code, message } }`.

---

## 8. Frontend

Two routes.

### `/` — Control Tower
1. **Command bar:** scenario, `as_of` replay slider, Run, parallel/sequential, health badge, LLM mode.
2. **Headline strip:** risk, **countdown**, compression ("N lines → 1 incident → 1 action").
3. **Agent trace:** live DAG; click an agent to see its decision, evidence and tools; rejected claims visible.
4. **Overview:** dataset profile, log volume and levels with anomaly bands, forecast overlay, service/node health heatmap.
5. **Timeline** of significant events.
6. **Predictions & actions:** risk, TTF with its kind, probability, runbook, recovery estimate, citations, Approve/Dismiss, report download.
7. **Evidence graph:** root cause highlighted; click for raw lines; cap about 50 nodes.
8. **Advisor drawer:** starter prompts, citations, verified and provider badges.

A **Findings** panel (key patterns, top anomalies, affected components, early signals) sits under the headline strip.

The judges asked for a simple, intuitive dashboard: lead with risk, findings and actions; keep the agent trace and graph one click away. Design loading, healthy ("no incident"), insufficient-evidence, error and disconnected states.

### `/evaluation`
Per §13, plus runtime chart and LLM tokens/latency.

---

## 9. Folder Structure

Target layout. The initial repo holds only `AGENTS.md`, `CLAUDE.md` and `plan.md`; everything else is created as the phases run.

```text
logpulse/
├── contracts/            schemas.py, feature_spec.json, mock_results.json, splits.json,
│                         scenarios.json, onset_rules.json, service_topology.json,
│                         runbooks.yaml, event_templates.csv
├── data/
│   ├── raw/hadoop_loghub/    full raw logs (git-ignored)
│   ├── demo/                 four demo applications, so a clean clone runs
│   ├── hadoop_loghub/        six event-ID sequence files (optional)
│   ├── processed/ cache/     generated (git-ignored)
│   └── artifacts/
├── ml/                   features.py, watchdog.py, train_classifier.py,
│                         train_early_warning.py, ttf_forecaster.py, evaluate_all.py
├── app.py                one command: free ports 8000 and 3000, start the API, then the dashboard
├── infra/kafka-compose.yml   ZooKeeper + Kafka, started by the API
├── sqlite_store/         pipeline.db journal (parsed events, agent stages, RAG tables)
├── app/                  main.py, state.py, orchestrator.py, bus/kafka_bus.py,
│                         RAG/ (retrieval for Ask Advisor),
│                         agents/{ingestion,anomaly,correlation,prediction,advisor,
│                         investigator,verifier}.py, tools/, adapters/, llm/, utils/
├── frontend/
├── tests/
├── docs/                 ARCHITECTURE.md
├── pyproject.toml, uv.lock, .python-version
├── Dockerfile.backend, Dockerfile.frontend, docker-compose.yml
└── .env.example, .gitignore, .dockerignore, README.md
```

`ml/features.py` and `ml/watchdog.py` are imported by the backend. Check LogHub's usage terms before committing `data/demo/`.

---

## 10. Two-Day Schedule & Priorities

### 10.1 Day 1: "The System's Eyes"
**Checkpoint:** *"Show us how you explored the logs, what key patterns you found, and what early signals indicate risk."*

| Organisers' step | We show |
| --- | --- |
| Ingest and explore | Dataset profile: formats, components, containers, time range |
| Parse and structure | Parquet with timestamp, component, level, error code, message, resource |
| Key events and metrics | Errors, warnings, restarts, timeouts, slow requests; volume and error rate; latency proxies; CPU/memory marked unavailable |
| Early anomalies | Statistical spikes + silent-task watchdog, each with snippets, metric and time window |
| Summarise | Findings panel: top anomalies and affected components |

**Must be running end to end by the Day 1 checkpoint**, not on mocks.

### 10.2 Day 2: "The System's Brain & Advisor"
**Checkpoint:** *"Show the end-to-end working solution that correlates, predicts and recommends with clear evidence."*

Build in this order: correlation, context and timeline → prediction, TTF, High/Medium/Low → recommendations with confidence, impact, recovery time → Advisor chat → Docker, slides, rehearsal. Stop adding features a few hours before the demo.

### 10.3 Priorities
Finish a tier before starting the next.

* **P0:** everything in the two tables above, plus evidence graph, Verifier, agent trace, approve/dismiss, template fallback, Docker, slides.
* **P1:** error-rate forecast chart (listed stretch goal), NL log query (listed stretch goal), `as_of` replay, `local_only` mode, Investigator, a basic `/evaluation` page.
* **P2 (only if Day 2 is ahead):** action graph with `interrupt()`, incident report, `/evaluation` polish, speed-up benchmark, OpenStack parser for real response-time charts (metrics only, no predictions).
* **Cut:** upload, MCP server, OpenTelemetry export, DLT adapter, Isolation Forest, Jev.

`as_of` is P1 to build, but contracts and causal features must support it from Phase 0.

---

## 11. Phases

### Phase 0: Setup & Contract Freeze (before splitting; allow 1–2 hours)
1. Add `.gitignore` **before** any `.env` or data exists (contents below).
2. `corepack enable` (pnpm); `uv python pin 3.12`; create `pyproject.toml`.
3. Download the raw logs (commands below) and check the counts against §2.2.
4. If a pre-trained classifier exists, record its features, labels, vocabulary and training applications. Otherwise Block 1 trains one from raw logs.
5. Only if reusing an event-ID classifier: copy the template table to `event_templates.csv` (with attribution); its IDs are the 1-based row of the first match, and Drain3 IDs will not match.
6. Write `splits.json` and `scenarios.json`. Pick the demo hold-out by a fixed rule **before** looking at results: for each scenario, the highest-numbered `application_id` of that class that has an application-master log.
7. Freeze `schemas.py`, `contracts.ts`, `mock_results.json`, and signatures of `features.py` and `watchdog.py`.
8. You (not an agent) test the Grok endpoint with your key. Confirm the hackathon allows an external LLM.

`.gitignore`:
```text
.env
.env.*
!.env.example
data/raw/
data/processed/
data/cache/
.venv/
__pycache__/
.pytest_cache/
.ruff_cache/
node_modules/
.next/
```

Raw data (the archive unpacks `abnormal_label.txt` and 55 `application_*` folders):
```bash
mkdir -p data/raw/hadoop_loghub
curl -L -o data/raw/Hadoop.tar.gz https://zenodo.org/record/3227177/files/Hadoop.tar.gz
tar -xzf data/raw/Hadoop.tar.gz -C data/raw/hadoop_loghub
```

`.env.example` (placeholders only; take the current model ID from the xAI console):
```text
GROK_API_KEY=
GROK_BASE_URL=https://api.x.ai/v1
GROK_MODEL=
OLLAMA_BASE_URL=http://ollama:11434/v1
OLLAMA_MODEL=qwen2.5:7b-instruct
LLM_MODE=auto
USE_JEV=false
CORS_ORIGINS=http://localhost:3000
NEXT_PUBLIC_API_URL=http://localhost:8000
NEXT_PUBLIC_USE_MOCKS=true
```

### Open Questions (answer before Phase 0 ends)
* Is an external LLM allowed?
* Does a pre-trained Agent 2 classifier exist?
* How many people are building?

### Work per Block per Day

| Block | Day 1 | Day 2 |
| --- | --- | --- |
| **1: ML** | Watchdog, causal features, statistical spikes, baselines | Failure-type classifier, early-warning model, TTF, `evaluate_all.py` |
| **2: Backend** | State, API, Agent 1, metrics, Agent 2, findings, orchestrator skeleton | Agents 3, 4, 7, 5; runbooks; LLM client; `/chat`; SSE trace |
| **3: Frontend** | Shell, typed client, mock mode; profile, charts, anomalies, findings; switch to live | Timeline, graph, predictions, actions, advisor drawer |

One Uvicorn worker: run state and SSE queues are in memory. Copy the mock fixture into `frontend/`, with a test that the copies match.

### Integration
Merge early: a thin end-to-end slice (parse → one chart on screen) before either side adds depth. On Day 2: real artifacts, `docker compose up` on a clean clone, key blanked and network off, rehearsal. Download the Ollama model in advance.

---

## 12. Production Hardening

| Area | Requirement |
| --- | --- |
| Containers | Multi-stage, non-root, healthchecks, `.dockerignore` excluding `.env` and raw data |
| Compose | `NEXT_PUBLIC_*` are baked at build time (build args); API URL must be browser-reachable |
| Ollama | Compose profile; a host install listens on `127.0.0.1`, unreachable from containers by default |
| Config | Typed settings; `.env.example`: `GROK_API_KEY`, `GROK_BASE_URL`, `GROK_MODEL`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `LLM_MODE`, `USE_JEV`, `CORS_ORIGINS` |
| Observability | Structured JSON logs with `run_id` and `agent`; no keys or full prompts |
| Limits | `/chat` rate and length limits, tool-call cap |
| Privacy | Mask hosts/IPs/tokens before any external LLM call |
| CI | Lint, tests, typecheck, build on push |
| Out of scope (organisers) | Full monitoring platform (Dynatrace, Grafana), live production integration, Kubernetes or multi-cluster setup, anything affecting other teams or shared infrastructure |
| Out of scope (ours) | Authentication, multi-tenancy, live streaming, horizontal scaling. Say so in the README |

### Required Tests
Multi-line parsing; watchdog on a hand-written log; no-future-data; split disjointness; contract (mock validates); parallel/sequential parity; LLM outage fallback; Verifier rejects a fake citation and an effect-before-cause claim; injection line in logs has no effect; normal scenario raises no High risk.

---

## 13. Evaluation Protocol
* Unit of evaluation: the **application**, never the container or line.
* Report balanced accuracy, specificity on normal runs, per-class precision/recall, confusion matrix and counts. F1 alone is not allowed: flagging everything already scores 0.89.
* Baselines: flag-all, duration-only, keyword rules.
* Lead time: before Hadoop's own report, in seconds and lines; false alarms per hour.
* Grounding: share of claims that pass the Verifier; citation validity.
* Compression ratio, latency per agent, LLM tokens per incident.
* Every figure is produced by `evaluate_all.py`.

---

## 14. Demo (≤ 5 minutes)
1. **Problem (20s):** thousands of lines, error arrives late.
2. **Normal run:** no alarm, no LLM call.
3. **Failure replayed:** countdown starts; Hadoop has not complained yet.
4. **Agent trace:** investigate, verify; show one rejected or abstained claim from a real run.
5. **Evidence graph** → raw lines.
6. **Approve** the runbook action (simulated), then the incident report if built.
7. **Ask** "Why is this failing?" and "Why is CPU high?".
8. **Pull the network / local-only:** still works.
9. **`/evaluation`:** baselines and limits.

Pick the demo application from the held-out set, and keep a cached run as backup.

### Slides (the whole talk, including the demo, is at most 5 minutes)
1. Problem: engineers read logs after the failure.
2. What we found in the data: stack-trace volume, few warnings beforehand, silent tasks.
3. Architecture: the agents and how they hand off.
4. Live demo (about 3 minutes).
5. Results against baselines, limits, next steps.

### The Organisers' Example Scenarios

| Scenario | What we can honestly show |
| --- | --- |
| Errors increasing before a failure | Error-rate trend; note that most Hadoop runs have few warnings beforehand |
| CPU/memory rising before degradation | Not in this data; say so |
| Many service errors, one root cause | Evidence graph |
| Response time spike before outage | Proxies: task duration, progress gaps, slow-read warnings |
| Normal spikes vs real anomalies | A normal run contains warnings but raises no High risk |

### Likely Questions

| Question | Answer |
| --- | --- |
| Why agents and not a pipeline? | Separate decisions, conditional routing, a tool-using investigator, a verifier that can send work back |
| Why not give everything to an LLM? | Numbers must be reproducible; claims must be checkable; logs may be confidential |
| Did you predict the fault before it happened? | No. We detect it before the platform reports it |
| How accurate is it? | Show held-out results with counts and baselines; the sample is small |
| Will it work on our logs? | Parsing, statistics, graph and advisor carry over; trained models need your labelled data |

## 15. Risks

| Risk | Mitigation |
| --- | --- |
| Too much scope | Tiers in §10; cut from the bottom |
| Watchdog weaker on held-out runs | Report it; rules and statistics still raise risk |
| ML does not beat baselines | Say so; ship the watchdog and rules |
| Slow or unavailable LLM | Template path, cached demo |
| Late integration | Thin slice early |

## 16. UI Language
Dark, high-contrast: green normal, amber medium, red high, cyan AI/fallback. Pair every colour with a text label.

---

## Appendix A: Research & Sources
Gathered December 2026. Paper figures come from page summaries; **open the paper before quoting a number to judges.**

### A.1 Published Work

| Source | Finding | Effect on design |
| --- | --- | --- |
| [Landauer, Skopik, Wurzenberger: critical review of log datasets (FSE 2024)](https://arxiv.org/abs/2309.02854) | Advises against Hadoop for evaluating sequence-based anomaly detection: mostly anomalous sequences, heavy overlap between normal and abnormal | Features from raw logs; honest evaluation (§13) |
| [Why do AI agents fail at cloud RCA?](https://arxiv.org/html/2602.09937v2) | Misreading evidence appeared in 71.2% of runs; prompt changes did not fix it | Verifier is code, not a prompt (§4.4) |
| [EviRCA](https://arxiv.org/pdf/2609.19825) | Deterministic evidence extraction then one LLM pass beat open agent loops at far lower cost | Evidence cards; capped tool calls (§4.3) |
| [Simple LLM harnesses for RCA](https://arxiv.org/abs/2610.35767) | Letting the model choose its own queries helped over fixed procedures | Investigator picks its tools |
| [OpenRCA 2.0](https://arxiv.org/abs/2606.27154) | Agents often name a right service without a verified propagation path | Graph-path check; "insufficient evidence" |

### A.2 Bosch Context

| Source | Point |
| --- | --- |
| [Bosch AI code of ethics, press release](https://bosch-presse.de/pressportal/de/en/ai-code-of-ethics-bosch-sets-company-guidelines-for-the-use-of-artificial-intelligence-208384.html) (2020) | Humans arbitrate AI decisions that affect people; safe, robust, explainable. Check for a newer version |
| [Bosch at CES 2026](https://www.bosch-presse.de/pressportal/de/en/ces-2026-bosch-is-shaping-the-future-of-mobility-manufacturing-and-technology-in-everyday-life-280384.html) | Agentic AI for manufacturing, with Microsoft |

### A.3 Data and Tooling
- [LogHub Hadoop raw logs (Zenodo)](https://zenodo.org/record/3227177/files/Hadoop.tar.gz)
- [Preprocessed sequence files and scripts](https://github.com/ait-aecid/anomaly-detection-log-datasets)
- [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts): need a checkpointer and thread ID.
- [OpenTelemetry GenAI agent spans](https://opentelemetry.io/docs/specs/semconv/gen-ai/gen-ai-agent-spans/index.md): still in development status, so optional.

### A.4 Caveats on the Watchdog Figures
Exploratory: all runs used and no hold-out; the "failure report" pattern is a rough proxy; normal runs are shorter, which flatters the false-alarm count; one network run has no application-master log. Block 1 re-measures on held-out applications before any figure is shown.
