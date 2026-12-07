"""Agent 4 - Failure Prediction: watchdog countdown, trained failure models, early warning and TTF trend maths.
Never an LLM.

Only `first_warning_at` and `warning_evidence` describe what was knowable at the time. Risk, failure type and
`evidence` are judged from the complete log.
"""
from __future__ import annotations

import pandas as pd

from app.config import Settings
from app.ml import early_warning, features
from app.ml.ttf_forecaster import forecast_ttf
from app.utils.metrics import stamp
from app.utils.progress import report
from app.utils.silence import HADOOP_TIMEOUT_SECONDS, THRESHOLD_SECONDS

RANK = {"Low": 0, "Medium": 1, "High": 2}


def level(score: float) -> str:
    return "High" if score >= 0.7 else "Medium" if score >= 0.4 else "Low"


def ttf_as_of(events: pd.DataFrame, moment_seconds: float, size: int, threshold: float) -> dict:
    """Forecast using only what had been logged by `moment_seconds` (no look-ahead)."""
    table = features.windows(events, size, "run").sort_values("window")
    seen = table[table["end_seconds"] <= moment_seconds]
    return forecast_ttf(seen["problem_rate"].to_numpy(), size, threshold)


def lines_known_by(rows: pd.DataFrame, moment_seconds: float) -> list[str]:
    """The latest problem lines (else any lines) a target had logged by `moment_seconds`."""
    seen = rows[rows["seconds"] <= moment_seconds]
    problem = seen[seen["signal"].notna() | seen["is_warn"] | seen["is_error"]]
    return (problem if len(problem) else seen).tail(5)["event_id"].tolist()


def run(events: pd.DataFrame, anomalies: dict, correlation: dict, settings: Settings) -> dict:
    report("Scoring time windows")
    scored = early_warning.score_windows(events, settings)
    table, size = scored["table"], scored["window_seconds"]
    _, ttf_threshold = early_warning.thresholds(settings)
    start = events["ts"].min()
    root = correlation["root_cause"]
    verdict = anomalies["classifier"]
    failure_type = root["failure_type"]
    if verdict["status"] == "ok" and verdict["predicted_label"] != "normal":
        failure_type = verdict["predicted_label"]
    suite = anomalies.get("model")
    # The job model is the trustworthy judge: when it says Low, stray Medium containers are not alarms.
    job_is_low = bool(suite) and suite["job"]["risk_level"] == "Low"
    trained = {c["container_id"]: c for c in suite["containers"]} if suite and not job_is_low else {}

    anomaly_score: dict[str, float] = {}
    for window in anomalies["windows"]:
        if window["is_anomaly"]:
            key = window["container_id"]
            anomaly_score[key] = max(anomaly_score.get(key, 0.0), window["score"])

    predictions = []
    targets, assessed = events["host_node"].nunique() + events["service"].nunique(), 0
    for target_type, column in (("node", "host_node"), ("service", "service")):
        for target, rows in events.groupby(column):
            assessed += 1
            report("Assessing targets", assessed, targets, {"Targets at risk": len(predictions)})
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
            # Trained models: a node is judged by its containers, a service by the ones holding its problem lines.
            own_containers = containers if target_type == "node" else set(relevant["container_id"])
            judged = [trained[c] for c in own_containers if c in trained]
            strongest = max(judged, key=lambda c: (RANK[c["risk_level"]], c["failure_probability"]), default=None)
            if strongest and strongest["risk_level"] != "Low" and RANK[strongest["risk_level"]] >= RANK[risk]:
                kind, score, risk = "model", strongest["failure_probability"], strongest["risk_level"]
            # With the job model saying Low, rules alone may raise a concern but not call it critical.
            if job_is_low and risk == "High":
                risk, score = "Medium", min(score, 0.69)
            silent = [t for t in anomalies.get("silent", []) if target_type == "node" and t["node"] == target]
            if silent and risk != "High":  # no normal run in the data stays silent this long
                kind, score, risk = "heuristic", 0.85, "High"
            if risk == "Low":
                continue
            alarms = windows[windows["alarm"]]
            warned = float(alarms["end_seconds"].min()) if len(alarms) else None
            source = None if warned is None else "baseline"
            early = [pd.Timestamp(c["early_warning_at"]) for c in judged if c["early_warning_at"]]
            if early:  # the trained early-warning model replaces the baseline's warning time
                warned, source = max((min(early) - start).total_seconds(), 0.0), "model"
            first_silent = min(silent, key=lambda t: t["alarm_at"], default=None)
            if first_silent:
                alarm = (pd.Timestamp(first_silent["alarm_at"]) - start).total_seconds()
                if warned is None or alarm < warned:
                    warned, source = alarm, "silent_task"
            critical = rows[rows["is_critical"]]
            onset = float(critical["seconds"].min()) if len(critical) else None
            as_of = warned if warned is not None else float(events["seconds"].max()) + size
            if source == "silent_task":  # counted from the warning to Hadoop's own task timeout
                ttf = {"ttf_seconds": float(HADOOP_TIMEOUT_SECONDS - THRESHOLD_SECONDS), "status": "task_timeout",
                       "confidence": 0.0}
            else:
                ttf = ttf_as_of(events, as_of, size, ttf_threshold)
            evidence = (relevant if len(relevant) else rows[rows["is_warn"]]).head(5)["event_id"].tolist()
            if kind == "model":  # lead with the lines the models reacted to
                reacted = [u["event_id"] for u in strongest["unexpected"][:3]]
                reacted += [r["event_id"] for r in strongest["reasons"] if r["event_id"]][:2]
                evidence = list(dict.fromkeys(reacted + evidence))[:5]
            known = []
            if warned is not None:  # a service may not have logged yet; then show what its containers had
                known = (lines_known_by(rows, warned) or lines_known_by(events[events["container_id"].isin(containers)], warned)
                         or lines_known_by(events, warned))
            if first_silent:
                evidence = list(dict.fromkeys([first_silent["event_id"], *evidence]))[:5]
                if source == "silent_task":
                    known = [first_silent["event_id"]]
            predictions.append({
                "target_type": target_type, "target": str(target), "failure_type": failure_type,
                "risk_level": risk, "risk_score": round(score, 3), "score_kind": kind,
                "ttf_seconds": ttf["ttf_seconds"], "ttf_status": ttf["status"], "ttf_confidence": ttf["confidence"],
                "first_warning_at": None if warned is None else stamp((start + pd.Timedelta(seconds=warned)).round("ms")),
                "onset_at": None if onset is None else stamp(start + pd.Timedelta(seconds=onset)),
                "lead_seconds": None if warned is None or onset is None else round(onset - warned, 1),
                "evidence": evidence, "warning_source": source, "warning_evidence": known,
            })
    # When the scores cannot separate two targets (equal to 2 decimals), lead with the machine the logs blame.
    blamed = root["suspect_node"] if root["failure_type"] == failure_type else None
    predictions.sort(key=lambda p: (-RANK[p["risk_level"]], -round(p["risk_score"], 2),
                                    not (p["target_type"] == "node" and p["target"] == blamed),
                                    -p["risk_score"], p["target_type"], p["target"]))
    for number, prediction in enumerate(predictions, 1):
        prediction["id"] = f"P{number:02d}"
    best = {kind: next((p["target"] for p in predictions if p["target_type"] == kind and p["target"] != "unknown"), None)
            for kind in ("node", "service")}
    return {"items": predictions, "highest_risk_node": best["node"], "highest_risk_service": best["service"],
            "failure_type": failure_type if predictions else "none", "note": scored["note"]}
