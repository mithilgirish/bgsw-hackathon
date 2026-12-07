"""Phase 1.3.2 - benchmark early warning and TTF, write data/artifacts/evaluation_report.json.

    python -m ml.evaluate_all            (run from the logpulse/ folder)

Inputs picked up automatically when teammates add them:
  data/artifacts/agent4_early_warning.joblib  (Phase 1.2) - an estimator with predict_proba, or a dict
        {"model", "feature_names", "window_seconds", "unit": "container"|"run",
         "threshold", "trained_on_runs": [...]}
  data/artifacts/agent2_metrics.json          (Phase 1.1) - write it with classification_metrics()
Without a trained model, a simple threshold detector fitted on hadoop_train is benchmarked instead,
which is also the bar the trained model should beat.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import (accuracy_score, average_precision_score, confusion_matrix,
                             precision_recall_fscore_support)

from contracts.evaluation_schema import SCHEMA_VERSION, ClassifierSection, EvaluationReport
from ml import _windows
from ml.ttf_forecaster import forecast_ttf

ROOT = Path(__file__).resolve().parents[1]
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

def split_ids(path: Path) -> set[tuple[str, str]]:
    """The AECID split files hold 'application/container,<template ids>' per line."""
    return {tuple(line.split(",", 1)[0].split("/", 1)) for line in path.read_text().splitlines() if line.strip()}


def in_split(table: pd.DataFrame, ids: set) -> np.ndarray:
    return np.array([key in ids for key in zip(table["run_id"], table["container"])])


def precursor_score(table: pd.DataFrame) -> np.ndarray:
    return table[["warn_count", "error_count", "retry_count", "timeout_count"]].sum(axis=1).to_numpy(float)


def load_scorer(artifacts: Path, logs: pd.DataFrame, train: set, window_seconds: int):
    """Return (window table with `score` and `alarm`, description)."""
    path = artifacts / "agent4_early_warning.joblib"
    if path.exists():
        import joblib  # only load files your own team produced: joblib can execute code

        bundle = joblib.load(path)
        bundle = bundle if isinstance(bundle, dict) else {"model": bundle}
        window_seconds = int(bundle.get("window_seconds", window_seconds))
        unit = bundle.get("unit", "container")
        names = list(bundle.get("feature_names") or getattr(bundle["model"], "feature_names_in_", _windows.FEATURES))
        table = _windows.windows(logs, window_seconds, unit)
        missing = [n for n in names if n not in table]
        if missing:
            raise ValueError(f"{path.name} expects features this evaluator does not compute: {missing}")
        inputs = table[names] if hasattr(bundle["model"], "feature_names_in_") else table[names].to_numpy()
        table["score"] = bundle["model"].predict_proba(inputs)[:, 1]
        threshold = float(bundle.get("threshold", 0.5))
        table["alarm"] = table["score"] >= threshold
        trained = bundle.get("trained_on_runs")
        info = {"source": "trained_model", "model_file": path.name, "alarm_threshold": threshold,
                "in_sample": None if trained is None else bool(set(trained) & set(logs["run_id"])),
                "window_seconds": window_seconds, "unit": unit}
        return table, info

    table = _windows.windows(logs, window_seconds, "container")
    table["score"] = precursor_score(table)
    healthy = table.loc[in_split(table, train), "score"]
    if healthy.empty:
        raise ValueError("None of the hadoop_train containers were found in the raw logs.")
    threshold = float(healthy.quantile(0.99))
    table["alarm"] = table["score"] > threshold
    info = {"source": "baseline_threshold", "model_file": None, "alarm_threshold": threshold,
            "in_sample": False, "window_seconds": window_seconds, "unit": "container"}
    return table, info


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
    clean = lambda v: None if v is None else round(float(v), 2)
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
    table = _windows.windows(logs, window_seconds, "run")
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
    median = lambda v: round(float(np.median(v)), 1) if v else None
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

def build_report(data_dir: Path, artifacts: Path, window_seconds: int = WINDOW_SECONDS) -> dict:
    raw = data_dir / "raw" / "Hadoop"
    logs = _windows.read_logs(raw)
    labels = _windows.read_labels(raw / "abnormal_label.txt")
    unknown = set(logs["run_id"]) - set(labels)
    if unknown:
        raise ValueError(f"Runs without a label: {sorted(unknown)}")
    train = split_ids(data_dir / "hadoop_loghub" / "hadoop_train")
    test_normal = split_ids(data_dir / "hadoop_loghub" / "hadoop_test_normal")

    table, info = load_scorer(artifacts, logs, train, window_seconds)
    classifier_file = artifacts / "agent2_metrics.json"
    classifier = (ClassifierSection.model_validate_json(classifier_file.read_text()).model_dump()
                  if classifier_file.exists()
                  else empty_classifier("Waiting for Phase 1.1 to write data/artifacts/agent2_metrics.json."))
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
        caveats.insert(0, "Early-warning figures are for a simple threshold baseline; no trained Agent 4 model yet.")
    elif info["in_sample"] is not False:
        caveats.insert(0, "The model may have been trained on the evaluated runs, so figures can be optimistic.")

    report = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "is_mock": False,
        "window_seconds": info["window_seconds"],
        "onset_definition": _windows.ONSET_DEFINITION,
        "dataset": {
            "runs": len(runs), "normal_runs": normal_runs, "abnormal_runs": len(runs) - normal_runs,
            "containers": int(logs.groupby(["run_id", "container"]).ngroups), "log_lines": len(logs),
            "train_containers": len(train), "test_normal_containers": len(test_normal),
        },
        "classifier": classifier,
        "early_warning": early_warning(table, info, logs, labels, test_normal),
        "ttf": ttf_benchmark(logs, labels, info["window_seconds"]),
        "runtime": {"status": "not_available", "sequential_ms": None, "parallel_ms": None, "speedup_x": None},
        "caveats": caveats,
    }
    return EvaluationReport.model_validate(report).model_dump()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--artifacts", type=Path, default=ROOT / "data" / "artifacts")
    parser.add_argument("--window-seconds", type=int, default=WINDOW_SECONDS)
    args = parser.parse_args()
    report = build_report(args.data_dir, args.artifacts, args.window_seconds)
    args.artifacts.mkdir(parents=True, exist_ok=True)
    target = args.artifacts / "evaluation_report.json"
    target.write_text(json.dumps(report, indent=2), encoding="utf-8")
    summary = {k: v for k, v in report["early_warning"].items() if k not in ("runs",)}
    print(json.dumps({"early_warning": summary, "ttf": report["ttf"], "dataset": report["dataset"]}, indent=1))
    print(f"wrote {target}")


if __name__ == "__main__":
    main()
