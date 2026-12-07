"""Phase 1.3.2 - benchmark early warning and TTF, write data/artifacts/evaluation_report.json.

    python -m app.ml.evaluate_all            (run from the logpulse/ folder)

Picks up automatically from app/ml/models/:
  agent4_early_warning.joblib  - from train_early_warning.py
  your classifier              - scored per container (see app/ml/classifier.py)
Without a trained model, a simple threshold detector fitted on hadoop_train is benchmarked instead,
which is also the bar the trained model should beat.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import accuracy_score, average_precision_score, confusion_matrix, precision_recall_fscore_support

from app.config import get_settings
from app.ml import classifier, features, loader
from app.ml import early_warning as early_warning_wrapper
from app.ml.ttf_forecaster import forecast_ttf
from app.utils import parsers
from app.utils.scenarios import raw_dir, split_ids
from contracts.evaluation_schema import SCHEMA_VERSION, ClassifierSection, EvaluationReport

CLASSES = ["normal", "disk_full", "machine_down", "network_disconnection"]
FAULTS = CLASSES[1:]
WINDOW_SECONDS = 30
HORIZON_WINDOWS = 4


# ---------------------------------------------------------------- Agent 2 (shape owned here)

def empty_classifier(note: str) -> dict:
    return {"status": "not_available", "note": note, "labels": CLASSES, "confusion_matrix": None,
            "accuracy": None, "macro_precision": None, "macro_recall": None, "macro_f1": None,
            "pr_auc": None, "samples": None}


def classification_metrics(y_true, y_pred, y_proba=None, note: str | None = None) -> dict:
    """For Phase 1.1.2. y_* hold class names; y_proba (optional) has one column per CLASSES entry."""
    precision, recall, f1, _ = precision_recall_fscore_support(
        y_true, y_pred, labels=CLASSES, average="macro", zero_division=0)
    pr_auc = None
    if y_proba is not None:
        scores = [average_precision_score(np.asarray(y_true) == name, np.asarray(y_proba)[:, i])
                  for i, name in enumerate(CLASSES) if name in set(y_true)]
        pr_auc = round(float(np.mean(scores)), 4)
    return {"status": "ok", "note": note, "labels": CLASSES,
            "confusion_matrix": confusion_matrix(y_true, y_pred, labels=CLASSES).tolist(),
            "accuracy": round(float(accuracy_score(y_true, y_pred)), 4),
            "macro_precision": round(float(precision), 4), "macro_recall": round(float(recall), 4),
            "macro_f1": round(float(f1), 4), "pr_auc": pr_auc, "samples": len(y_true)}


# ---------------------------------------------------------------- inputs

def in_split(table: pd.DataFrame, ids: set) -> np.ndarray:
    return np.array([key in ids for key in zip(table["run_id"], table["container"])])


def load_scorer(models: Path, logs: pd.DataFrame, train: set, window_seconds: int):
    """Return (window table with `score` and `alarm`, description)."""
    path = models / loader.EARLY_WARNING
    if path.exists():
        bundle, description = loader.load_bundle(path)
        if bundle is None:
            raise ValueError(f"{path.name} could not be loaded: {description}")
        table, threshold, info = early_warning_wrapper.model_scores(bundle, logs, window_seconds)
        trained = bundle.get("trained_on_runs")
        return table, {"source": "trained_model", "model_file": path.name, "alarm_threshold": threshold,
                       "trained_on_runs": set(trained or []),
                       "in_sample": None if trained is None else False, **info}

    table = features.windows(logs, window_seconds, "container")
    table["score"] = early_warning_wrapper.precursor_score(table)
    healthy = table.loc[in_split(table, train), "score"]
    if healthy.empty:
        raise ValueError("None of the hadoop_train containers were found in the raw logs.")
    threshold = float(healthy.quantile(0.99))
    table["alarm"] = table["score"] > threshold
    return table, {"source": "baseline_threshold", "model_file": None, "alarm_threshold": threshold,
                   "trained_on_runs": set(), "in_sample": False, "window_seconds": window_seconds,
                   "unit": "container"}


def classifier_section(settings, logs_dir: Path, labels: dict, test_normal: set, artifacts: Path) -> dict:
    """Score your classifier (if present) per container on test_normal plus every abnormal container."""
    bundle, description = loader.load_bundle(loader.classifier_path(settings.models_dir))
    if bundle is not None:
        y_true, y_pred, rows = [], [], []
        for run_id, label in sorted(labels.items()):
            files = [f for f in sorted((logs_dir / run_id).glob("*.log"))
                     if label != "normal" or (run_id, f.stem) in test_normal]
            if not files:
                continue
            proba = classifier.predict_containers(bundle, parsers.parse_files(files), settings)
            y_true += [label] * len(proba)
            y_pred += proba.idxmax(axis=1).tolist()
            rows += proba.reindex(columns=CLASSES, fill_value=0.0).to_numpy().tolist()
        return classification_metrics(
            y_true, y_pred, np.array(rows),
            note=f"{description}, one sample per container, labelled by its run. If the model was trained on "
                 "these files the figures are optimistic.")
    saved = artifacts / "agent2_metrics.json"
    if saved.exists():
        return ClassifierSection.model_validate_json(saved.read_text()).model_dump()
    return empty_classifier("No separate per-container classifier is installed." if description == "not found" else description)

# ---------------------------------------------------------------- early warning

def spread(values) -> dict | None:
    if len(values) == 0:
        return None
    low, mid, high = np.percentile(values, [25, 50, 75])
    return {k: round(float(v), 2) for k, v in
            dict(median=mid, p25=low, p75=high, min=min(values), max=max(values)).items()}


def rate(flagged: int, total: int) -> dict:
    return {"flagged": int(flagged), "total": int(total), "rate": round(flagged / total, 4) if total else 0.0}


def run_result(run_id: str, scenario: str, onset: float | None, alarm: float | None, seconds: np.ndarray) -> dict:
    lead = lines = None
    if onset is not None and alarm is not None:
        lead = onset - alarm
        if lead > 0:
            lines = int(((seconds >= alarm) & (seconds < onset)).sum())
    if scenario == "normal":
        outcome = "quiet" if alarm is None else "false_alarm"
    elif onset is None:
        outcome = "missed" if alarm is None else "alarm_without_onset"
    elif alarm is None:
        outcome = "missed"
    else:
        outcome = "early" if lead > 0 else "late"
    def clean(v):
        return None if v is None else round(float(v), 2)

    return {"run_id": run_id, "scenario": scenario, "onset_seconds": clean(onset),
            "first_alarm_seconds": clean(alarm), "lead_seconds": clean(lead), "lead_lines": lines,
            "outcome": outcome}


def early_warning(table: pd.DataFrame, info: dict, logs: pd.DataFrame, labels: dict, test_normal: set) -> dict:
    onsets = logs[logs["is_critical"]].groupby("run_id")["seconds"].min().to_dict()
    alarms = table[table["alarm"]].groupby("run_id")["end_seconds"].min().to_dict()
    seconds = {run: g["seconds"].to_numpy() for run, g in logs.groupby("run_id")}
    runs = [run_result(r, labels[r], onsets.get(r), alarms.get(r), seconds[r]) for r in sorted(seconds)]

    abnormal = [r for r in runs if r["scenario"] != "normal"]
    normal = [r for r in runs if r["scenario"] == "normal"]
    early = [r for r in runs if r["scenario"] != "normal" and r["outcome"] == "early"]

    if info["unit"] == "container":
        held_out = table[in_split(table, test_normal)].groupby(["run_id", "container"])["alarm"].any()
        container_rate = rate(held_out.sum(), len(held_out))
    else:  # a run-level model cannot be scored per container
        container_rate = rate(0, 0)

    # Window level: "does a serious fault start within the next N windows?" Post-onset windows are excluded.
    onset = table["run_id"].map(onsets)
    abnormal_run = table["run_id"].map(labels) != "normal"
    before = onset.isna() | (table["end_seconds"] <= onset)
    usable = before & (abnormal_run | in_split(table, test_normal) if info["unit"] == "container" else True)
    positive = abnormal_run & onset.notna() & (onset - table["end_seconds"] <= HORIZON_WINDOWS * info["window_seconds"])
    y = positive[usable].to_numpy()
    pr_auc = round(float(average_precision_score(y, table.loc[usable, "score"])), 4) if y.any() else None

    by_scenario = []
    for name in FAULTS:
        group = [r for r in abnormal if r["scenario"] == name]
        warned = [r for r in group if r["outcome"] == "early"]
        by_scenario.append({
            "scenario": name, "runs": len(group),
            "runs_with_onset": sum(r["onset_seconds"] is not None for r in group),
            "alarmed": sum(r["first_alarm_seconds"] is not None for r in group), "early": len(warned),
            "median_lead_minutes": round(float(np.median([r["lead_seconds"] for r in warned])) / 60, 2) if warned else None,
            "median_lead_lines": float(np.median([r["lead_lines"] for r in warned])) if warned else None,
        })

    with_onset = [r for r in abnormal if r["onset_seconds"] is not None]
    return {
        "source": info["source"], "model_file": info["model_file"], "in_sample": info["in_sample"],
        "alarm_threshold": round(info["alarm_threshold"], 4), "horizon_windows": HORIZON_WINDOWS,
        "lead_time_minutes": spread([r["lead_seconds"] / 60 for r in early]),
        "lead_time_lines": spread([r["lead_lines"] for r in early]),
        "runs_with_onset": len(with_onset), "early": len(early),
        "late": sum(r["outcome"] == "late" for r in with_onset),
        "missed": sum(r["outcome"] == "missed" for r in with_onset),
        "fpr_normal_containers": container_rate,
        "fpr_normal_runs": rate(sum(r["outcome"] == "false_alarm" for r in normal), len(normal)),
        "detection_rate_abnormal_runs": rate(sum(r["first_alarm_seconds"] is not None for r in abnormal), len(abnormal)),
        "window_pr_auc": pr_auc,
        "window_positive_rate": round(float(y.mean()), 4) if len(y) else None,
        "by_scenario": by_scenario, "runs": runs,
    }


# ---------------------------------------------------------------- TTF

def ttf_benchmark(logs: pd.DataFrame, labels: dict, window_seconds: int) -> dict:
    """Replay every run window by window. The failure threshold for a run is learned from the others."""
    table = features.windows(logs, window_seconds, "run")
    onsets = logs[logs["is_critical"]].groupby("run_id")["seconds"].min().to_dict()
    at_onset = {}
    for run_id, onset in onsets.items():
        if labels[run_id] != "normal":
            row = table[(table["run_id"] == run_id) & (table["window"] == int(onset // window_seconds))]
            value = float(row["problem_rate"].iloc[0])
            if value > 0:  # a task-failure line at INFO level carries no rate to learn from
                at_onset[run_id] = value
    if not at_onset:
        raise ValueError("No abnormal run has a warning or error at onset; cannot set a TTF threshold.")

    errors, actuals, covered, forecasts, total = [], [], set(), 0, 0
    leave_one_out_guess = []
    false_windows = normal_windows = 0
    for run_id, group in table.groupby("run_id", sort=False):
        others = [v for r, v in at_onset.items() if r != run_id]
        threshold = float(np.median(others or list(at_onset.values())))
        values = group.sort_values("window")["problem_rate"].to_numpy()
        ends = group.sort_values("window")["end_seconds"].to_numpy()
        onset = onsets.get(run_id)
        # Comparison guess: the typical remaining time seen in the other abnormal runs, whatever the logs say.
        remaining = [onsets[r] - e for r, e in zip(table["run_id"], table["end_seconds"])
                     if r != run_id and labels[r] != "normal" and r in onsets and e <= onsets[r]]
        typical = float(np.median(remaining)) if remaining else 0.0
        for i, end in enumerate(ends):
            result = forecast_ttf(values[: i + 1], window_seconds, threshold)
            if labels[run_id] == "normal":
                normal_windows += 1
                false_windows += result["status"] in ("forecast", "threshold_exceeded")
            elif onset is not None and end <= onset:
                total += 1
                if result["status"] in ("forecast", "threshold_exceeded"):
                    forecasts += 1
                    covered.add(run_id)
                    actuals.append(onset - end)
                    errors.append(abs(result["ttf_seconds"] - (onset - end)))
                    leave_one_out_guess.append(abs(typical - (onset - end)))
    def median(v):
        return round(float(np.median(v)), 1) if v else None

    return {
        "threshold": round(float(np.median(list(at_onset.values()))), 4),
        "signal": f"share of WARN/ERROR/FATAL lines per {window_seconds}s window, whole run",
        "forecasts_before_onset": forecasts, "windows_before_onset": total,
        "coverage": round(forecasts / total, 4) if total else 0.0, "runs_with_forecast": len(covered),
        "median_abs_error_seconds": median(errors), "median_actual_seconds": median(actuals),
        "baseline_median_abs_error_seconds": median(leave_one_out_guess),
        "false_forecast_windows_normal": rate(false_windows, normal_windows),
    }


# ---------------------------------------------------------------- report

def trained_models_section(models_dir: Path) -> dict | None:
    """The training run's own cross-validation figures. None if the model card has none."""
    try:
        card = json.loads((models_dir / "model_card.json").read_text(encoding="utf-8"))
        job = card["metrics"]["job_level"]
        return {
            "jobs": job["n_jobs"], "normal_jobs": job["n_normal_jobs"],
            "held_out_jobs": len(card.get("held_out_jobs", [])),
            "failure_type_accuracy": round(job["job_type_accuracy_mean"], 4),
            "failure_type_accuracy_std": round(job["job_type_accuracy_std"], 4),
            "majority_baseline": round(job["majority_baseline"], 4),
            "job_detector_roc_auc": round(job["job_detector_roc_auc_mean"], 4),
            "job_detector_roc_auc_std": round(job["job_detector_roc_auc_std"], 4),
            "early_warning": [{
                "log_seen_percent": int(row["log_seen"].rstrip("%")),
                "roc_auc": row["roc_auc_distinguishable"],
                "caught_at_high": row["caught_at_High (faulty, distinguishable)"],
                "false_alarms_at_high": row["false_alarms_at_High (normal)"],
            } for row in card["metrics"]["early_warning"]],
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def build_report(data_dir: Path, artifacts: Path, models_dir: Path | None = None,
                 window_seconds: int = WINDOW_SECONDS) -> dict:
    settings = replace(get_settings(), data_dir=data_dir)
    if models_dir is not None:
        settings = replace(settings, models_dir=models_dir)
    raw = raw_dir(data_dir)
    logs = features.read_logs(raw)
    labels = features.read_labels(raw / "abnormal_label.txt")
    unknown = set(logs["run_id"]) - set(labels)
    if unknown:
        raise ValueError(f"Runs without a label: {sorted(unknown)}")
    train = split_ids(data_dir / "hadoop_loghub" / "hadoop_train")
    test_normal = split_ids(data_dir / "hadoop_loghub" / "hadoop_test_normal")

    table, info = load_scorer(settings.models_dir, logs, train, window_seconds)
    # A trained model is scored only on runs it never saw, when that leaves both kinds of run.
    scored_logs, scored_table = logs, table
    if info["trained_on_runs"]:
        unseen = set(logs["run_id"]) - info["trained_on_runs"]
        if {labels[r] == "normal" for r in unseen} == {True, False}:
            scored_logs = logs[logs["run_id"].isin(unseen)]
            scored_table = table[table["run_id"].isin(unseen)].reset_index(drop=True)
        else:
            info["in_sample"] = True
    classifier_result = classifier_section(settings, raw, labels, test_normal, artifacts)
    runs = logs["run_id"].unique()
    normal_runs = sum(labels[r] == "normal" for r in runs)

    caveats = [
        "Almost every run, faulty ones included, still ends with the job succeeding. Onset means the first "
        "serious fault line, not a crashed job.",
        f"Only {normal_runs} normal and {len(runs) - normal_runs} abnormal runs: treat every figure as indicative.",
        "hadoop_train and hadoop_test_normal are split by container, so they share runs.",
        "TTF confidence is a fit-quality heuristic, not a probability.",
    ]
    if info["source"] == "baseline_threshold":
        caveats.insert(0, "The early-warning headline, time-to-failure and per-run figures measure a simple "
                          "threshold baseline, not the trained models the dashboard uses.")
    elif info["in_sample"] is not False:
        caveats.insert(0, "The model may have been trained on the evaluated runs, so figures can be optimistic.")
    elif len(scored_logs) < len(logs):
        caveats.insert(0, f"Early-warning figures use only the {scored_logs['run_id'].nunique()} runs the model "
                          "was not trained on.")

    report = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "is_mock": False,
        "window_seconds": info["window_seconds"],
        "onset_definition": features.ONSET_DEFINITION,
        "dataset": {
            "runs": len(runs), "normal_runs": normal_runs, "abnormal_runs": len(runs) - normal_runs,
            "containers": int(logs.groupby(["run_id", "container"]).ngroups), "log_lines": len(logs),
            "train_containers": len(train), "test_normal_containers": len(test_normal),
        },
        "classifier": classifier_result,
        "early_warning": early_warning(scored_table, info, scored_logs, labels, test_normal),
        "ttf": ttf_benchmark(logs, labels, info["window_seconds"]),
        "runtime": {"status": "not_available", "sequential_ms": None, "parallel_ms": None, "speedup_x": None},
        "caveats": caveats,
        "trained_models": trained_models_section(settings.models_dir),
    }
    return EvaluationReport.model_validate(report).model_dump()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    settings = get_settings()
    parser.add_argument("--data-dir", type=Path, default=settings.data_dir)
    parser.add_argument("--artifacts", type=Path, default=settings.data_dir / "artifacts")
    parser.add_argument("--models", type=Path, default=settings.models_dir)
    parser.add_argument("--window-seconds", type=int, default=WINDOW_SECONDS)
    args = parser.parse_args()
    report = build_report(args.data_dir, args.artifacts, args.models, args.window_seconds)
    args.artifacts.mkdir(parents=True, exist_ok=True)
    target = args.artifacts / "evaluation_report.json"
    target.write_text(json.dumps(report, indent=2), encoding="utf-8")
    summary = {k: v for k, v in report["early_warning"].items() if k not in ("runs",)}
    print(json.dumps({"early_warning": summary, "ttf": report["ttf"], "dataset": report["dataset"]}, indent=1))
    print(f"wrote {target}")


if __name__ == "__main__":
    main()
