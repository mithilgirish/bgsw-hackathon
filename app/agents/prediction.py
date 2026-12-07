"""Agent 4 - Failure Prediction: early-warning scores + TTF trend maths. Never an LLM."""
from __future__ import annotations

import pandas as pd

from app.config import Settings
from app.ml import early_warning, features
from app.ml.ttf_forecaster import forecast_ttf
from app.utils.metrics import stamp


RANK = {"Low": 0, "Medium": 1, "High": 2}


def level(score: float) -> str:
    return "High" if score >= 0.7 else "Medium" if score >= 0.4 else "Low"


def ttf_as_of(events: pd.DataFrame, moment_seconds: float, size: int, threshold: float) -> dict:
    """Forecast using only what had been logged by `moment_seconds` (no look-ahead)."""
    table = features.windows(events, size, "run").sort_values("window")
    seen = table[table["end_seconds"] <= moment_seconds]
    return forecast_ttf(seen["problem_rate"].to_numpy(), size, threshold)


def run(events: pd.DataFrame, anomalies: dict, correlation: dict, settings: Settings) -> dict:
    scored = early_warning.score_windows(events, settings)
    table, size = scored["table"], scored["window_seconds"]
    _, ttf_threshold = early_warning.thresholds(settings)
    start = events["ts"].min()
    root = correlation["root_cause"]
    verdict = anomalies["classifier"]
    failure_type = root["failure_type"]
    if verdict["status"] == "ok" and verdict["predicted_label"] != "normal":
        failure_type = verdict["predicted_label"]

    anomaly_score: dict[str, float] = {}
    for window in anomalies["windows"]:
        if window["is_anomaly"]:
            key = window["container_id"]
            anomaly_score[key] = max(anomaly_score.get(key, 0.0), window["score"])

    predictions = []
    for target_type, column in (("node", "host_node"), ("service", "service")):
        for target, rows in events.groupby(column):
            containers = set(rows["container_id"])
            if scored["unit"] == "container" and target_type == "node":
                windows = table[table["container"].isin(containers)]
            elif scored["unit"] == "container":
                # A service shares containers with others, so only windows holding its own problem lines count.
                own = rows[rows["is_warn"] | rows["is_error"] | rows["signal"].notna()]
                keys = set(zip(own["container_id"], (own["seconds"] // size).astype(int)))
                windows = table[[k in keys for k in zip(table["container"], table["window"])]]
            else:
                windows = table
            model_score = float(windows["score"].max()) if len(windows) else 0.0
            relevant = rows[rows["signal"].notna() | rows["is_error"]]
            detector_score = max((anomaly_score.get(c, 0.0) for c in containers), default=0.0) if len(relevant) else 0.0
            # A model may raise risk but never hide a fault already visible in the logs. A calibrated
            # probability of a rare event is small, so its own alarm threshold decides "Medium".
            kind, score, risk = scored["kind"], model_score, level(model_score)
            if kind == "calibrated" and risk != "High":
                risk = "Medium" if len(windows) and windows["alarm"].any() else "Low"
            if RANK[level(detector_score)] > RANK[risk] or (kind == "heuristic" and detector_score > score):
                kind, score, risk = "heuristic", detector_score, level(detector_score)
            if risk == "Low":
                continue
            alarms = windows[windows["alarm"]]
            warned = float(alarms["end_seconds"].min()) if len(alarms) else None
            critical = rows[rows["is_critical"]]
            onset = float(critical["seconds"].min()) if len(critical) else None
            as_of = warned if warned is not None else float(events["seconds"].max()) + size
            ttf = ttf_as_of(events, as_of, size, ttf_threshold)
            evidence = (relevant if len(relevant) else rows[rows["is_warn"]]).head(5)["event_id"].tolist()
            predictions.append({
                "target_type": target_type, "target": str(target), "failure_type": failure_type,
                "risk_level": risk, "risk_score": round(score, 3), "score_kind": kind,
                "ttf_seconds": ttf["ttf_seconds"], "ttf_status": ttf["status"], "ttf_confidence": ttf["confidence"],
                "first_warning_at": None if warned is None else stamp(start + pd.Timedelta(seconds=warned)),
                "onset_at": None if onset is None else stamp(start + pd.Timedelta(seconds=onset)),
                "lead_seconds": None if warned is None or onset is None else round(onset - warned, 1),
                "evidence": evidence,
            })
    predictions.sort(key=lambda p: (-RANK[p["risk_level"]], -p["risk_score"], p["target_type"], p["target"]))
    for number, prediction in enumerate(predictions, 1):
        prediction["id"] = f"P{number:02d}"
    best = {kind: next((p["target"] for p in predictions if p["target_type"] == kind and p["target"] != "unknown"), None)
            for kind in ("node", "service")}
    return {"items": predictions, "highest_risk_node": best["node"], "highest_risk_service": best["service"],
            "failure_type": failure_type if predictions else "none", "note": scored["note"]}
