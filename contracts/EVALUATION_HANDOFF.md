# Phase 1.3 handoff

## For the frontend (`/evaluation`, and TTF in the Predictions table)

| File | Use |
|---|---|
| `contracts/evaluation_report.ts` | TypeScript types |
| `contracts/mock_evaluation_report.json` | mock with **every** section filled; `is_mock: true`, classifier and runtime numbers are invented |
| `data/artifacts/evaluation_report.json` | the real report, which `GET /evaluation` should return |
| `contracts/evaluation_report.schema.json` | JSON Schema, if you want runtime validation |

Build against the mock, then check against the real file, which has nulls the mock does not.

| Page element | Field |
|---|---|
| Confusion matrix | `classifier.confusion_matrix` + `classifier.labels` |
| Accuracy / precision / recall / F1 / PR-AUC cards | `classifier.*` |
| Lead time (minutes, log lines) | `early_warning.lead_time_minutes.median`, `lead_time_lines.median` |
| Normal false-positive rate | `early_warning.fpr_normal_containers` **and** `fpr_normal_runs` |
| Per-scenario chart | `early_warning.by_scenario` |
| Per-run table | `early_warning.runs` |
| TTF accuracy | `ttf.median_abs_error_seconds` next to `ttf.baseline_median_abs_error_seconds` |
| Sequential vs parallel chart | `runtime` |
| Banner | `caveats` (show all), and a "baseline" badge when `early_warning.source == "baseline_threshold"` |

Rules:
- `classifier.status` and `runtime.status` can be `"not_available"`: show an empty state, not zeros.
- Any `| null` field means "not measurable". `Rate.total == 0` means the same.
- Show both false-positive rates. Per container looks far better than per run.
- TTF: show a time only for `status` `forecast` or `threshold_exceeded`; otherwise show the status in words.
  Do not render `confidence` as "x% chance".

## For the backend

- `GET /evaluation`: return `data/artifacts/evaluation_report.json`; fill `runtime` from your timing logs
  (set `status: "ok"`).
- Agent 4: `forecast_ttf(problem_rates, window_seconds, threshold)` from `ml/ttf_forecaster.py`.
  `problem_rates` = share of WARN/ERROR/FATAL lines per window for the whole run, oldest first.
  Use `window_seconds` and `ttf.threshold` from the report.

## For Phases 1.1 and 1.2

- 1.1: build `data/artifacts/agent2_metrics.json` with `ml.evaluate_all.classification_metrics(...)`.
- 1.2: save `data/artifacts/agent4_early_warning.joblib` as
  `{"model", "feature_names", "window_seconds", "unit": "container"|"run", "threshold", "trained_on_runs"}`.
  Feature names the evaluator computes: `error_count, warn_count, error_rate_delta, unique_templates,
  retry_count, timeout_count, log_volume`.
- Then re-run the evaluation. Nothing on the frontend changes.

## Reproduce

Data (not for git): extract `Hadoop.tar.gz` from [Zenodo record 3227177](https://zenodo.org/records/3227177)
into `data/raw/Hadoop/`, and copy the six `hadoop_*` files from the
[AECID repo](https://github.com/ait-aecid/anomaly-detection-log-datasets/tree/main/hadoop_loghub)
into `data/hadoop_loghub/`.

From `logpulse/` (needs numpy, pandas, scikit-learn, pydantic, joblib, pytest):

    python -m ml.evaluate_all
    python -m pytest tests/test_ml_evaluation.py

## Not yet agreed

`contracts/` did not exist, so these files are a proposal. If someone freezes `contracts/schemas.py`,
import `EvaluationReport` and `TTFForecast` from `evaluation_schema.py` instead of redefining them.
The other `ResultPayload` fields for `/` are not covered here.
