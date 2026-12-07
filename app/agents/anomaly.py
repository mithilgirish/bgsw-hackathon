"""Agent 2 - Anomaly Detection: your classifier + statistics + optional Isolation Forest / Jev."""
from __future__ import annotations

import numpy as np
import pandas as pd

from app.config import Settings
from app.llm import jev_client
from app.ml import classifier, early_warning, features, isoforest
from app.utils.metrics import stamp
from app.utils.signals import WEIGHTS

MAX_ANOMALIES = 200


def spikes(values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(z-score against the previous 10 windows, IQR upper-fence breach). No look-ahead in the z-score."""
    series = pd.Series(values, dtype=float)
    history = series.shift(1).rolling(10, min_periods=3)
    z = ((series - history.mean()) / history.std().clip(lower=1.0)).fillna(0.0)
    q1, q3 = series.quantile([0.25, 0.75])
    return z.to_numpy(), (series > q3 + 1.5 * max(q3 - q1, 1.0)).to_numpy()


def run(events: pd.DataFrame, settings: Settings) -> dict:
    size = settings.window_seconds
    table = features.windows(events, size, "container")
    problem = early_warning.precursor_score(table)
    alarm_threshold, _ = early_warning.thresholds(settings)
    outliers = isoforest.outlier_windows(events, settings)
    start = events["ts"].min()
    node_of = events.groupby("container_id")["host_node"].first().to_dict()
    window_index = (events["seconds"] // size).astype(int)
    by_window = dict(tuple(events.groupby([events["container_id"], window_index])))

    z_volume, iqr_volume, z_problem = np.zeros(len(table)), np.zeros(len(table), bool), np.zeros(len(table))
    for _, positions in table.groupby("container", sort=False).indices.items():
        z_volume[positions], iqr_volume[positions] = spikes(table["log_volume"].to_numpy()[positions])
        z_problem[positions], _ = spikes(problem[positions])

    found = []
    for i, row in enumerate(table.itertuples(index=False)):
        lines = by_window.get((row.container, row.window))
        if lines is None:
            continue
        signals = lines["signal"].dropna()
        serious = bool(lines["is_critical"].any()) or any(WEIGHTS[s] == 3 for s in signals)
        burst = problem[i] > alarm_threshold
        volume_spike = bool(iqr_volume[i] and z_volume[i] > 3)
        outlier = (row.container, row.window) in outliers and problem[i] > 0
        detectors = [name for name, hit in (
            ("fault_signature", serious), ("error_rate_threshold", burst), ("z_score", z_problem[i] > 3),
            ("volume_spike", volume_spike), ("isolation_forest", outlier)) if hit]
        if serious:
            kind, severity, score = "fault_signature", "High", 0.9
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
        begin = start + pd.Timedelta(seconds=row.window * size)
        found.append({
            "window_start": stamp(begin), "window_end": stamp(begin + pd.Timedelta(seconds=size)),
            "container_id": str(row.container), "node": node_of.get(row.container, "unknown"),
            "kind": kind, "is_anomaly": kind != "normal_spike", "severity": severity,
            "score": round(float(score), 3), "detectors": detectors, "evidence": evidence,
        })

    notes: list[str] = []
    if settings.use_jev:
        found, note = jev_client.prefilter(found, events, settings)
        notes.append(note)
    order = {"High": 0, "Medium": 1, "Low": 2}
    found.sort(key=lambda a: (not a["is_anomaly"], order[a["severity"]], a["window_start"]))
    total = sum(a["is_anomaly"] for a in found)
    found = sorted(found[:MAX_ANOMALIES], key=lambda a: a["window_start"])
    for number, anomaly in enumerate(found, 1):
        anomaly["id"] = f"A{number:03d}"
    return {"windows": found, "anomaly_count": int(total), "classifier": classifier.classify(events, settings),
            "notes": notes}
