# LogPulse — Predictive Incident Intelligence (model training)

> **In this repository** `models/` and `data/` are left out. The same model files are in `app/ml/models`, and
> `uv run python -m scripts.setup_data` downloads the dataset. Copy them back here to run this folder on its own.

Bosch hackathon · model training by Chaitanya.
ML models that read Hadoop job logs, **detect anomalies, predict failures early, diagnose the failure type and
recommend actions**, packaged as a Python class and a FastAPI service for the agents and dashboard.

Full plan, design decisions and results: **[Plan.md](Plan.md)** · short summary of the work for reviewers: **[docs/REVIEWER_GUIDE.md](docs/REVIEWER_GUIDE.md)**.

## Dataset
[`hadoop_loghub`](https://github.com/ait-aecid/anomaly-detection-log-datasets/tree/main/hadoop_loghub)
(Loghub Hadoop, pre-parsed into event-template sequences): 55 jobs — 11 normal, 44 with injected
*disk full / machine down / network disconnection* faults — 978 containers, 349 event templates. Included in `data/raw/`.

## Models
| Model | Purpose |
|---|---|
| Novelty, PCA, Isolation Forest, **DeepLog (LSTM)** | Label-free anomaly detection + evidence (unexpected / never-seen events) |
| **LightGBM** failure model | Container failure probability + per-prediction explanations |
| LightGBM early-warning model | Same prediction from a partial (still-growing) log |
| LightGBM / logistic regression job models | Job failure detection and failure-type diagnosis |

## Results (5-fold cross-validation grouped by job)
| What | Result |
|---|---|
| Failure model, distinguishable containers | ROC-AUC 0.91 |
| Early warning, 75% of log seen | 52% of faulty containers at High risk, 5% false alarms |
| Failure type per job | 86% ± 3% accuracy (baseline 64%) |
| Job failure detection | ROC-AUC 0.81 ± 0.03 (only 11 normal jobs — high variance) |

## Quick start
```bash
python -m venv .venv
.venv\Scripts\activate            # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
```
Run `notebooks/01 → 04` in order to retrain (≈3–5 min on CPU), or use the included `models/` directly:

```bash
uvicorn src.api:app --port 8000     # API docs at http://localhost:8000/docs
```
```python
import sys; sys.path.insert(0, "src")
from logpulse_inference import LogPulsePredictor, summarize_for_llm
p = LogPulsePredictor("models", "data/raw/templates/Hadoop_templates.csv")
result = p.analyze_job("application_x", {"application_x/container_x_01_000001": [29, 42, 61], ...})
print(summarize_for_llm(result))    # context for the Advisor LLM agent
```
If the included models fail to load (different library versions), re-run the notebooks.

Run the smoke tests: `pytest -q`

## Structure
```
notebooks/   01 data & EDA · 02 anomaly detection · 03 failure prediction · 04 export & inference
src/         logpulse_common.py · logpulse_inference.py · api.py
tests/       smoke tests for the packaged models (pytest)
docs/        REVIEWER_GUIDE.md — what was built, why, and how performance was improved
models/      trained models + model_card.json
reports/     metrics (csv/json) and charts
data/raw/    dataset + event templates
```
