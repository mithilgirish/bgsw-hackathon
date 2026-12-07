# Evaluation page handoff (`/evaluation`)

General API notes are in the top-level README.

| File | Use |
|---|---|
| `contracts/evaluation_report.ts` | TypeScript types |
| `contracts/mock_evaluation_report.json` | every section filled; `is_mock: true`, classifier and runtime numbers are invented |
| `data/artifacts/evaluation_report.json` | the real report; `GET /api/evaluation` returns it with `runtime` filled in |
| `contracts/evaluation_report.schema.json` | JSON Schema |

| Page element | Field |
|---|---|
| Confusion matrix | `classifier.confusion_matrix` + `classifier.labels` |
| Accuracy / precision / recall / F1 / PR-AUC | `classifier.*` |
| Lead time (minutes, log lines) | `early_warning.lead_time_minutes.median`, `lead_time_lines.median` |
| Normal false-positive rate | `early_warning.fpr_normal_containers` **and** `fpr_normal_runs` |
| Per-scenario chart, per-run table | `early_warning.by_scenario`, `early_warning.runs` |
| Time-to-failure accuracy | `ttf.median_abs_error_seconds` next to `ttf.baseline_median_abs_error_seconds` |
| Sequential vs parallel | `runtime` (Advisor step excluded) |
| Banner | all of `caveats`; a "baseline" badge when `early_warning.source == "baseline_threshold"` |

Rules:
- `status: "not_available"` means show an empty state, not zeros. The classifier stays so until a model is added.
- Any `null`, or `Rate.total == 0`, means "not measurable".
- TTF: show a time only for `forecast` or `threshold_exceeded`. `confidence` is not a probability.

After adding a model, run `python -m app.ml.evaluate_all`; the shape does not change.
