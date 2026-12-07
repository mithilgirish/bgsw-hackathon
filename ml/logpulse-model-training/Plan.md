# LogPulse — Predictive Incident Intelligence · Model Training Plan

> Bosch hackathon · Model training owner: Chaitanya
> Scope of this document: **everything the ML models need**. Frontend, backend, and agents are covered only
> where they connect to the models (inputs, outputs, API contract).

---

## 1. Project Overview

**Problem.** Build an AI agent system that reads historical application/infrastructure logs and
(1) understands them, (2) detects anomalies, (3) correlates events, (4) predicts failures **before they happen**, and
(5) recommends preventive actions with evidence.

**My part.** Train and package the ML "brain" that the agents call:

| Agent (3–5 required) | Model(s) behind it | Question it answers |
|---|---|---|
| Log Analysis Agent | Event-template parser + feature builder | "What happened in this job/container?" |
| Anomaly Detection Agent | Novelty baseline, PCA, Isolation Forest, **DeepLog LSTM** | "Is this behaviour abnormal, and which events are unexpected?" |
| Prediction Agent | **LightGBM** failure classifier + **early-warning (prefix) model** + risk scorer | "Will this job fail, how likely, how early can we tell?" |
| Root-Cause / Correlation Agent | **LightGBM failure-type classifier** + feature contributions | "What kind of failure is it (disk full / machine down / network)?" |
| Advisor Agent (LLM) | Uses the JSON output of all of the above | "Why is this risky and what should I do?" |

**Dataset.** `hadoop_loghub` from `ait-aecid/anomaly-detection-log-datasets` (see §1.1).

### 1.1 Dataset — what we have and whether there is a better one

**What we have (verified by loading it):**

| | Normal | disk_full | machine_down | network_disconnection | Total |
|---|---|---|---|---|---|
| Jobs (YARN applications) | 11 | 9 | 28 | 7 | **55** |
| Containers (sequences) | 167 | 152 | 523 | 136 | **978** |

* Each line = one container → a sequence of event-template IDs (349 templates, e.g. *"Container killed on request"*).
* Faults were **injected deliberately** (disk filled, machine shut down, network cable pulled) → we have ground
  truth *and* the failure type. That is exactly the "known failure scenario for validation" the guidelines ask for.

**Three issues found during exploration (they drive the design):**

1. **Label noise — 75% of "abnormal" containers are identical to normal ones** (612 / 811). Labels are given per
   *job*, not per container; most containers of a faulty job never notice the fault.
   → Evaluate at **two levels**: container and **job** (a job is flagged if any of its containers is).
2. **The per-fault files were parsed with an older template set** — 118 sequences are missing events that the
   normal files contain. → Take sequences from `hadoop_test_abnormal`, use the per-fault files *only* for labels.
3. **No timestamps, no CPU/memory metrics** in this pre-parsed version. → "Predict before failure" is done with
   **prefix-based early warning** (how early in a job's log stream can we raise the alarm), not wall-clock forecasting.

**Is there a better dataset?**

| Option | Pros | Cons | Verdict |
|---|---|---|---|
| **hadoop_loghub (given, pre-parsed)** | Small, clean, labelled failure *types*, injected faults | No timestamps/metrics, label noise | ✅ **Primary** — it's what the organisers gave; use it |
| **Raw Loghub Hadoop logs** (Zenodo record 3227177, `Hadoop.tar.gz`; parse with `hadoop_parse.py` in the same repo) | *Same* jobs + **timestamps** and raw text → real time windows, event timeline, time-to-failure | Extra parsing step (~1 h) | ⭐ **Best upgrade** — same labels, unlocks the timeline & stretch goals |
| HDFS v1 (Loghub) | Big (575k sessions), the standard benchmark | Per-block labels only, no failure types; published review (Landauer et al., 2024 — cited by this repo) shows it is "too easy": simple novelty detection already scores near-perfect | ❌ Not better for this problem |
| BGL (Loghub) | Timestamps, node IDs, alert labels per line → good for time-to-failure | 4.7M lines, alerts ≠ incidents, no metrics | Optional add-on for the time-to-failure demo |
| Microservice fault-injection datasets with logs + metrics + traces (e.g. the TrainTicket-based ones from Eadro / Nezha research) | Have CPU/memory/latency + root-cause service → match the "CPU rising before degradation" scenarios best | Heavy, different schema, may not be allowed | Only if organisers allow outside data |

**Decision:** train on the given `hadoop_loghub` now (all notebooks run on it), and design the pipeline so the
**raw Hadoop logs** (with timestamps) can be dropped in later for the timeline / time-to-failure stretch goals.

---

## 2. Tech Stack

| Layer | Choice | Why |
|---|---|---|
| Language / env | Python 3.10+, Jupyter (`.ipynb`) in VS Code | Required by team; reproducible notebooks |
| Data | pandas, numpy, pyarrow (Parquet) | Fast, typed storage between notebooks |
| Classic ML | scikit-learn (PCA, IsolationForest, metrics, CV), **LightGBM** | Small tabular data → gradient boosting is the strongest, fastest choice; built-in feature contributions for explanations (no SHAP dependency needed) |
| Deep learning | **PyTorch** (DeepLog LSTM) | Sequence model; small enough for CPU (GPU optional) |
| Viz | matplotlib, seaborn | EDA + evaluation plots for the presentation |
| Packaging | joblib, `torch.save`, JSON configs, `src/logpulse_inference.py` | Backend teammate imports one class |
| Agents (teammates) | LangGraph / CrewAI + LLM | Consumes our JSON output |

---

## 3. Core Features (ML side)

1. **Log understanding** — event templates → readable text; error-like event tagging; per-container features.
2. **Anomaly detection (no labels needed)** — learns "normal" only, so it can catch failure types never seen before.
3. **Failure prediction (supervised)** — probability that a container/job belongs to a failing run.
4. **Early warning** — same prediction from only the first 25 / 50 / 75 % of a log stream.
5. **Failure-type diagnosis** — disk_full vs machine_down vs network_disconnection → drives recommendations.
6. **Risk scoring** — High / Medium / Low per container and per job.
7. **Explanations** — top contributing events (template text + count) and DeepLog's "unexpected event" positions.
8. **Recommendations** — knowledge base keyed by failure type + evidence events (handed to the Advisor LLM).

---

## 4. Models — what we train and why

| # | Model | Type | Input | Why this model | What it gives the agents |
|---|---|---|---|---|---|
| M0 | **Novelty baseline** (unseen events / unseen bigrams vs. normal) | Rule, normal-only | Event sequence | The 2024 review of these datasets shows this simple method is often as good as deep models; 100% explainable | "Event E326 never appears in normal runs" |
| M1 | **PCA reconstruction error** (Xu et al.) | Unsupervised | Event-count vector | Classic log-AD baseline; fast; shows we benchmarked properly | Anomaly score |
| M2 | **Isolation Forest** | Unsupervised | Event counts + stats | Handles unusual *volumes* (error bursts, retry storms) | Anomaly score |
| M3 | **DeepLog (LSTM next-event prediction)** | Semi-supervised (normal only) | Sliding window of last 10 events | Learns *order* of events, not just counts; flags the exact position where the log stopped looking normal → evidence | Anomaly score + list of unexpected events |
| M4 | **LightGBM binary classifier** | Supervised | Event counts + stats | Best accuracy on small tabular data; trains in seconds; per-prediction feature contributions | P(failure) + top reasons |
| M5 | **LightGBM early-warning model** | Supervised, trained on prefixes | Features of the first k% of a sequence | Turns detection into **prediction**: alarm before the job finishes / fails | P(failure) at 25/50/75 % progress |
| M6 | **LightGBM failure-type classifier** | Supervised, multi-class | Same features (distinguishable abnormal containers) | Root-cause category → which runbook to recommend | disk / machine / network + probabilities |
| M7 | **Risk scorer** | Thresholds on out-of-fold probabilities | Outputs of M0–M5 | Agents need High/Med/Low, not raw scores | Risk level per container |
| M8 | **Job-level detector + job failure type** | Small LightGBM (detector) · logistic regression (type) | Event counts summed over the job's containers, share of containers containing each event, job structure | Job labels are clean (the fault hit the whole job); both picked by comparing candidates over 8 random job splits | Job risk + job failure type |

**Models deliberately *not* used:** LogBERT / transformers / LLM fine-tuning — 978 sequences (167 normal) is far too
little; they would overfit, train slowly, and add nothing a judge can verify. The LLM is used where it shines: the
Advisor agent explaining our model outputs.

**Features (per container):** counts of each of the 349 events (`E1..E349`), sequence length, #unique events,
#error-like events, error ratio, longest repeated-event run, #distinct bigrams, ApplicationMaster flag.

**Handling the label noise:** supervised models are trained twice — (a) with all labels, (b) dropping abnormal
containers that are identical to normal ones — and we report which works better. Job-level metrics are the headline.

---

## 5. Evaluation Protocol

* **5-fold grouped cross-validation by job** (StratifiedGroupKFold on failure type) — containers of one job never
  appear in both train and test. A single holdout would contain only ~2 normal jobs, too few to trust.
* **Metrics:** Precision, Recall, F1, ROC-AUC, PR-AUC — at **container level** and **job level**;
  macro-F1 + confusion matrix for failure type; **detection rate vs. % of log seen** for early warning.
* **Thresholds:** unsupervised models → 99th percentile of scores on *training normal* data (no label leakage);
  supervised → chosen on out-of-fold predictions; risk bands: High ≥ precision-90% threshold, Medium ≥ best-F1 threshold.
* **Sanity checks:** a "distinguishable subset" score (excluding the 612 identical sequences), so we can say honestly
  how well the model does on the containers that *can* be told apart.

---

## 6. Authentication

Not part of the ML scope. Models are loaded server-side only; the inference module never handles user credentials.
(Backend teammate: simple JWT or no auth for the demo — out of scope for the hackathon judging.)

## 7. Frontend Pages (what the models feed)

| Page | Model output shown |
|---|---|
| Overview / service health | Job risk levels (M7), count of anomalies per failure type |
| Job detail | Container table with anomaly score, P(failure), risk, failure type |
| Evidence view | Unexpected events from DeepLog (M3) + top feature contributions (M4) with template text |
| Early-warning view | Risk curve vs. % of log processed (M5) |
| Advisor chat | LLM answer grounded in the JSON below |

## 8. Backend Architecture (integration point)

```
Log file / sequence ──► Log Analysis Agent ──► features
                                    │
              ┌─────────────────────┼──────────────────────┐
              ▼                     ▼                      ▼
     Anomaly Agent (M0–M3)  Prediction Agent (M4,M5)  Root-cause Agent (M6)
              └──────────────► Risk scorer (M7) ◄──────────┘
                                    │  JSON
                                    ▼
                     Advisor Agent (LLM) + Recommendation KB ──► Dashboard / API
```

The backend either runs the ready-made service `uvicorn src.api:app --port 8000` (docs at `/docs`) or imports
`src/logpulse_inference.py → LogPulsePredictor` and calls:

```python
p = LogPulsePredictor("models/")
p.analyze_container(container_id, [63, 92, 128, ...])   # -> dict
p.analyze_job({container_id: event_list, ...})          # -> dict with per-container + job risk
```

## 9. Database Collections (suggested, for the backend teammate)

| Collection | Key fields |
|---|---|
| `templates` | event_id, template, is_error_like |
| `containers` | container_id, app_id, event_sequence, failure_type (ground truth, if known) |
| `predictions` | container_id, model_version, anomaly_score, p_failure, risk_level, failure_type_pred, evidence[], created_at |
| `jobs` | app_id, job_risk, n_flagged_containers, dominant_failure_type |
| `recommendations` | app_id, failure_type, actions[], confidence |

## 10. API Endpoints (served by backend, powered by our module)

| Method | Endpoint | Model call |
|---|---|---|
| POST | `/api/analyze/container` | `analyze_container` |
| POST | `/api/analyze/job` | `analyze_job` |
| GET | `/api/jobs/{app_id}/risk` | cached `analyze_job` result (backend adds this; not in `src/api.py`) |
| GET | `/api/models/info` | `models/model_card.json` (versions + metrics) |

**Output contract (per container):**
```json
{
  "container_id": "...", "anomaly_score": 0.91, "is_anomaly": true,
  "p_failure": 0.87, "risk_level": "High",
  "failure_type": "network_disconnection", "failure_type_proba": {"disk_full": 0.05, "machine_down": 0.15, "network_disconnection": 0.80},
  "evidence": [{"event_id": 326, "template": "...", "reason": "never seen in normal runs", "count": 812}],
  "top_features": [{"feature": "E44", "template": "Failed to renew lease ...", "contribution": 1.9}],
  "recommendations": ["Check network connectivity between NodeManager and ResourceManager", "..."]
}
```

## 11. Folder Structure

```
chaitanya_training/
├── Plan.md
├── requirements.txt
├── data/
│   ├── raw/hadoop_loghub/        # given dataset (6 files)
│   ├── raw/templates/Hadoop_templates.csv
│   └── processed/                # parquet outputs of NB01
├── notebooks/
│   ├── 01_data_preparation_eda.ipynb      # load, clean, EDA, features, grouped folds
│   ├── 02_anomaly_detection.ipynb         # M0–M3 (normal-only training) + CV evaluation
│   ├── 03_failure_prediction.ipynb        # M4–M6 (+ early warning, risk bands, explanations)
│   └── 04_export_and_inference.ipynb      # retrain on all data, save, test LogPulsePredictor, model card
├── src/
│   ├── logpulse_common.py        # shared feature code, novelty detector, DeepLog (training == inference)
│   ├── logpulse_inference.py     # LogPulsePredictor + summarize_for_llm() for the Advisor agent
│   └── api.py                    # ready-made FastAPI service (uvicorn src.api:app)
├── models/                        # *.joblib, deeplog.pt, configs, model_card.json
└── reports/                       # plots + metrics CSV/JSON for the presentation
```

## 12. Development Phases (2-day hackathon)

| Phase | When | Work | Done when |
|---|---|---|---|
| P0 Setup | Day 1, first hour | venv, `pip install -r requirements.txt`, data in place | NB01 runs |
| P1 Understand logs | Day 1 morning | NB01: load, data-quality fixes, EDA, features, folds | Milestone 1 ✔ — checkpoint slides on patterns |
| P2 Anomaly detection | Day 1 afternoon | NB02: M0–M3, CV metrics, evidence extraction | Milestone 2 ✔ — "early signals with evidence" |
| P3 Prediction | Day 2 morning | NB03: M4–M6, early-warning curve, risk bands, explanations | Milestone 3 ✔ — predict + explain |
| P4 Package | Day 2 midday | NB04 + `src/logpulse_inference.py`, JSON contract, model card | Backend can call it |
| P5 Integrate & demo | Day 2 afternoon | Help wire agents/dashboard, pick 2–3 demo jobs (one per failure type) | End-to-end demo |
| Stretch | if time | Raw Hadoop logs → timestamps → event timeline + time-to-failure; BGL add-on | — |

## 13. UI and UX Requirements (for model outputs)

* Always show **risk + reason together** (never a bare score).
* Use template text, not event IDs, in every explanation.
* Colour risk consistently: High = red, Medium = amber, Low = green.
* Show the early-warning curve to make "predict before failure" visible in the demo.

## 14. Security Requirements

* Models load only from the local `models/` folder; no pickles from untrusted sources.
* Input validation in the inference module: event IDs must be integers in `1..349`; sequence length capped
  (e.g. 200k events) to avoid memory abuse.
* No raw log text is sent to an external LLM unless the team agrees — the Advisor gets template text + scores.
* Pin library versions in `requirements.txt`; fixed random seed (42) for reproducibility.

## 15. Final Expected Outcome

* 4 notebooks that run top-to-bottom on the given dataset and save all artefacts.
* Benchmarked anomaly detectors (M0–M3) and supervised predictors (M4–M6) with **job-level** and container-level
  5-fold grouped CV metrics, plus an early-warning curve.
* `LogPulsePredictor` returning risk, failure type, evidence and recommendations as JSON for the agents and dashboard.
* Presentation-ready plots in `reports/` and an honest model card (including the label-noise finding).

---

## 16. How to run (Windows, everything on D:)

```powershell
cd "D:\VS CODE\chaitanya_training"
python -m venv .venv                 # the environment lives inside the project folder on D:
.venv\Scripts\activate
pip install -r requirements.txt
```
Open the folder in VS Code, pick the `.venv` kernel, and run the notebooks in order **01 → 02 → 03 → 04**
(about 3–5 minutes in total on a laptop CPU; a GPU is optional). Re-running them regenerates `data/processed/`,
`models/` and `reports/` with your installed library versions.

## 17. Results (5-fold cross-validation grouped by job)

| What | Result |
|---|---|
| Anomaly detectors, distinguishable containers (ROC-AUC) | Novelty 0.78 · PCA 0.86 · Isolation Forest 0.85 · DeepLog 0.80 |
| DeepLog at ~7% false alarms | catches 67% of network-disconnection and 53% of machine-down containers (distinguishable) |
| LightGBM failure model, distinguishable containers | ROC-AUC 0.91 · F1 0.86 (clean-label training beat all-label training) |
| Early warning (High-risk threshold) | 25% of log seen: 22% caught, 2% false alarms · 75% seen: 52% caught, 5% false alarms |
| Failure type per job | **86% ± 3% accuracy** over 8 random job splits (majority baseline 64%) |
| Job-level failure detection | ROC-AUC **0.81 ± 0.03** over 8 splits; at the chosen threshold ≈75% of faulty jobs caught, ≈20–27% of normal jobs flagged — limited by only 11 normal jobs |
| Inference speed | ~0.5 s per job (15–20 containers) on CPU |

Full numbers: `reports/*.csv|json`, collected in `models/model_card.json`.

**Tried and not adopted** (no gain beyond the noise across random splits): event-pair (bigram) features for the
container model (+0.007 AUC for 600 extra features), feeding anomaly scores into the failure model (slightly worse),
averaging two job detectors (no gain). Raw timestamped logs (Zenodo) would unlock time-to-failure, but must be
downloaded manually.
