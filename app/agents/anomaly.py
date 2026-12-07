"""Agent 2 - Anomaly Detection: silent-task watchdog, the trained M3 DeepLog model (plus the rest of the suite),
statistics and fault signatures. A custom classifier in app/ml/models still works, and Isolation Forest / Jev are optional."""
from __future__ import annotations

import numpy as np
import pandas as pd

from app.config import Settings
from app.llm import jev_client
from app.ml import classifier, early_warning, features, isoforest, suite
from app.utils.metrics import stamp
from app.utils.progress import report
from app.utils.signals import WEIGHTS
from app.utils.silence import silent_tasks

MAX_ANOMALIES = 200
MIN_SURPRISES = 3  # DeepLog surprises needed in one window to report it on its own


def deeplog_windows(analysis: dict | None, events: pd.DataFrame, window_index: pd.Series) -> dict:
    """(container, window) -> event_ids DeepLog did not expect, for containers above its alarm level."""
    if not analysis:
        return {}
    window_of = dict(zip(events["event_id"], window_index))
    container_of = dict(zip(events["event_id"], events["container_id"]))
    hits: dict = {}
    for lines in analysis["miss_lines"].values():
        for event_id in dict.fromkeys(lines):
            hits.setdefault((container_of[event_id], window_of[event_id]), []).append(event_id)
    reported = {key: ids for key, ids in hits.items() if len(ids) >= MIN_SURPRISES}
    for container in {key[0] for key in hits}:  # a flagged container always shows its worst window
        worst = max((key for key in hits if key[0] == container), key=lambda key: len(hits[key]))
        reported[worst] = hits[worst]
    return reported


def spikes(values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(z-score against the previous 10 windows, IQR upper-fence breach). Both use earlier windows only."""
    series = pd.Series(values, dtype=float)
    history = series.shift(1).rolling(10, min_periods=3)
    z = ((series - history.mean()) / history.std().clip(lower=1.0)).fillna(0.0)
    earlier = series.shift(1).expanding(min_periods=3)
    q1, q3 = earlier.quantile(0.25), earlier.quantile(0.75)
    return z.to_numpy(), (series > q3 + 1.5 * (q3 - q1).clip(lower=1.0)).to_numpy()


def run(events: pd.DataFrame, settings: Settings) -> dict:
    size = settings.window_seconds
    report("Cutting time windows")
    table = features.windows(events, size, "container")
    report("Looking for outlier windows", facts={"Time windows": len(table)})
    problem = early_warning.precursor_score(table)
    alarm_threshold, _ = early_warning.thresholds(settings)
    outliers = isoforest.outlier_windows(events, settings)
    start = events["ts"].min()
    node_of = events.groupby("container_id")["host_node"].first().to_dict()
    window_index = (events["seconds"] // size).astype(int)
    by_window = dict(tuple(events.groupby([events["container_id"], window_index])))
    notes: list[str] = []
    try:
        analysis = suite.analyze(events, settings)
    except Exception as error:  # the other detectors still run
        analysis = None
        notes.append(f"Trained model suite failed: {type(error).__name__}: {error}"[:300])
    sequence_hits = deeplog_windows(analysis, events, window_index)
    votes = {c["container_id"]: c["detector_votes"] for c in analysis["containers"]} if analysis else {}

    z_volume, iqr_volume, z_problem = np.zeros(len(table)), np.zeros(len(table), bool), np.zeros(len(table))
    for _, positions in table.groupby("container", sort=False).indices.items():
        z_volume[positions], iqr_volume[positions] = spikes(table["log_volume"].to_numpy()[positions])
        z_problem[positions], _ = spikes(problem[positions])

    found = []
    for i, row in enumerate(table.itertuples(index=False)):
        if i % 50 == 0:
            report("Judging time windows", i, len(table), {"Anomalous windows": sum(a["is_anomaly"] for a in found)})
        lines = by_window.get((row.container, row.window))
        if lines is None:
            continue
        signals = lines["signal"].dropna()
        serious = bool(lines["is_critical"].any()) or any(WEIGHTS[s] == 3 for s in signals)
        burst = problem[i] > alarm_threshold
        volume_spike = bool(iqr_volume[i] and z_volume[i] > 3)
        outlier = (row.container, row.window) in outliers and problem[i] > 0
        surprises = sequence_hits.get((row.container, row.window), [])
        detectors = [name for name, hit in (
            ("deeplog", bool(surprises)), ("fault_signature", serious), ("error_rate_threshold", burst), ("z_score", z_problem[i] > 3),
            ("volume_spike", volume_spike), ("isolation_forest", outlier)) if hit]
        if serious:
            kind, severity, score = "fault_signature", "High", 0.9
        elif surprises:
            kind = "sequence_anomaly"  # High only when a second trained detector agrees on the container
            severity, score = ("High", 0.75) if votes.get(str(row.container), 0) >= 2 else ("Medium", 0.6)
        elif burst:
            kind, severity = "problem_burst", "Medium"
            score = min(0.5 + 0.03 * (problem[i] - alarm_threshold), 0.85)
        elif outlier:
            kind, severity, score = "model_outlier", "Low", 0.45
        elif volume_spike and problem[i] == 0:
            kind, severity, score = "normal_spike", "Low", 0.1  # busy, but nothing is going wrong
        else:
            continue
        relevant = lines[lines["signal"].notna() | lines["is_warn"] | lines["is_error"]]
        evidence = (relevant if len(relevant) else lines).head(5)["event_id"].tolist()
        if surprises:
            evidence = list(dict.fromkeys(surprises[:3] + evidence))[:5]
        begin = start + pd.Timedelta(seconds=row.window * size)
        found.append({
            "window_start": stamp(begin), "window_end": stamp(begin + pd.Timedelta(seconds=size)),
            "container_id": str(row.container), "node": node_of.get(row.container, "unknown"),
            "kind": kind, "is_anomaly": kind != "normal_spike", "severity": severity,
            "score": round(float(score), 3), "detectors": detectors, "evidence": evidence,
        })

    report("Looking for silent tasks", facts={"Anomalous windows": sum(a["is_anomaly"] for a in found)})
    silent = silent_tasks(events)
    for task in silent:
        found.append({
            "window_start": stamp(task["alarm_at"]),
            "window_end": stamp(task["alarm_at"] + pd.Timedelta(seconds=size)),
            "container_id": str(task["container_id"]), "node": task["node"], "kind": "silent_task", "is_anomaly": True,
            "severity": "High", "score": 0.85, "detectors": ["silent_task_watchdog"], "evidence": [task["event_id"]],
        })

    if settings.use_jev and settings.llm_mode == "auto":  # Jev is an outside service
        found, note = jev_client.prefilter(found, events, settings)
        notes.append(note)
    order = {"High": 0, "Medium": 1, "Low": 2}
    found.sort(key=lambda a: (not a["is_anomaly"], order[a["severity"]], a["window_start"]))
    total = sum(a["is_anomaly"] for a in found)
    found = sorted(found[:MAX_ANOMALIES], key=lambda a: a["window_start"])
    for number, anomaly in enumerate(found, 1):
        anomaly["id"] = f"A{number:03d}"
    label = classifier.classify(events, settings)
    if label["status"] == "not_available" and analysis:  # a custom classifier, if present, takes precedence
        label = suite.verdict(analysis)
    if analysis:
        del analysis["miss_lines"]
    return {"windows": found, "anomaly_count": int(total), "classifier": label, "model": analysis, "notes": notes,
            "silent": silent}
