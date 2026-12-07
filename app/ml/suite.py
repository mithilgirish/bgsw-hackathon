"""Runs the trained suite (M3 DeepLog first) on parsed log events and keeps the proof for every verdict.

Training worked on template-id sequences. Here each id also remembers the log line it came from, so
"DeepLog did not expect event 57 here" becomes a real, citable line.
"""
from __future__ import annotations

from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path

import pandas as pd

from app.config import Settings
from app.utils.event_ids import load_matcher
from app.utils.metrics import stamp
from app.utils.progress import report

FILES = (
    "deeplog.pt", "deeplog_config.json", "anomaly_thresholds.json", "novelty.json", "prediction_config.json",
    "pca.joblib", "iforest.joblib", "lgbm_failure.joblib", "lgbm_early_warning.joblib", "lgbm_failure_type.joblib",
    "job_failure_detector.joblib", "job_failure_type.joblib",
)
EARLY_STEPS = 10  # the early-warning model is replayed on the first 10%, 20%, ... 100% of each log
LISTED = 6        # grounding lines kept per container


def status(models_dir: Path) -> str:
    """"ready", "not found", or what is missing."""
    missing = [name for name in FILES if not (models_dir / name).is_file()]
    if not missing:
        absent = [name for name in ("torch", "lightgbm") if find_spec(name) is None]
        return f"error: missing Python packages {', '.join(absent)}" if absent else "ready"
    return "not found" if "deeplog.pt" in missing else f"error: missing {', '.join(missing)}"


def templates_file(settings: Settings) -> Path:
    return settings.data_dir / "hadoop_loghub" / "Hadoop_templates.csv"


@lru_cache(maxsize=2)
def _load(models_dir: str, templates: str, modified: int):
    from app.ml.trained.inference import LogPulsePredictor  # imports torch and lightgbm

    return LogPulsePredictor(models_dir, templates)


def predictor(settings: Settings):
    """Loaded once per process; reloaded when a model file changes."""
    modified = max((settings.models_dir / name).stat().st_mtime_ns for name in FILES)
    return _load(str(settings.models_dir), str(templates_file(settings)), modified)


def sequences(events: pd.DataFrame, templates: Path) -> dict[str, tuple[list[int], list[str]]]:
    """container -> (template ids, event_id of the log line behind each id).

    Stack-trace lines are included, as in hadoop_train / hadoop_test_normal / hadoop_test_abnormal.
    """
    matcher = load_matcher(str(templates))
    if matcher is None:
        raise ValueError(f"Missing {templates.name} in data/hadoop_loghub.")
    found = {}
    containers = events["container_id"].nunique()
    for number_of_container, (container, group) in enumerate(events.groupby("container_id", sort=True), 1):
        report("Matching event templates", number_of_container, containers)
        ids, owners = [], []
        group = group.sort_values("line_no")  # file order, not timestamp order
        for event_id, lines in zip(group["event_id"], group["physical_lines"]):
            for line in lines:
                number = matcher.id_of_line(line)
                if number is not None:
                    ids.append(number)
                    owners.append(event_id)
        if ids:
            found[str(container)] = (ids, owners)
    return found


def _early_warning(model, container: str, ids: list[int], owners: list[str], rows: dict) -> tuple[str | None, float]:
    """First moment the early-warning model said High, using only what had been logged by then."""
    ends = sorted({max(5, round(len(ids) * step / EARLY_STEPS)) for step in range(1, EARLY_STEPS + 1)})
    ends = [min(end, len(ids)) for end in ends]
    from app.ml.trained.common import seq_features

    is_am = int(model._is_am(container))
    table = pd.DataFrame([{**seq_features(ids[:end], model.n_events, model.error_ids), "is_am": is_am}
                          for end in ends])[model.feature_cols].astype(float)
    for end, probability in zip(ends, model.m_early.predict_proba(table)[:, 1]):
        if probability >= model.t_high:
            # lines may be slightly out of time order: the prefix is known once its latest line is written
            return stamp(max(rows[event_id]["ts"] for event_id in owners[:end])), float(probability)
    return None, 0.0


def _unexpected(model, misses: list[int], top, ids: list[int], owners: list[str], rows: dict) -> list[dict]:
    """The most telling DeepLog surprises first: error/warning lines, then the rest in time order."""
    ranked = sorted(misses, key=lambda p: (not rows[owners[p]]["problem"], p))
    listed, seen, used = [], set(), set()
    for position in ranked:
        number = ids[position]
        if number in seen or owners[position] in used:  # one entry per event type and per log line
            continue
        seen.add(number)
        used.add(owners[position])
        listed.append({
            "event_id": owners[position], "template_id": number, "template": model.templates[number - 1],
            "expected": [model.templates[int(e) - 1] for e in top[position] if e > 0][:3],
        })
        if len(listed) == LISTED:
            break
    return listed


def _reasons(features: list[dict], ids: list[int], owners: list[str]) -> list[dict]:
    """LightGBM's strongest reasons, each tied to a log line when the feature is an event that occurred."""
    reasons = []
    for item in features:
        name = item["feature"]
        number = int(name[1:]) if name.startswith("E") and name[1:].isdigit() else None
        line = owners[ids.index(number)] if number in ids else None
        reasons.append({"feature": name, "value": item["value"], "contribution": item["contribution"],
                        "meaning": str(item["meaning"]), "event_id": line})
    return reasons


def analyze(events: pd.DataFrame, settings: Settings) -> dict | None:
    """None when no suite is installed. Raises if it is installed but cannot run."""
    state = status(settings.models_dir)
    if state == "not found":
        return None
    if state != "ready":
        raise RuntimeError(state)
    from app.ml.trained.common import deeplog_predict

    report("Loading the trained models")
    model = predictor(settings)
    per_container = sequences(events, templates_file(settings))
    if not per_container:
        raise ValueError("No log line matched a known event template.")
    problem = events["is_warn"] | events["is_error"] | events["signal"].notna()
    rows = {event_id: {"ts": ts, "problem": bool(bad), "node": node}
            for event_id, ts, bad, node in zip(events["event_id"], events["ts"], problem, events["host_node"])}
    app_id = str(events["app_id"].iloc[0])
    job = model.analyze_job(app_id, {name: ids for name, (ids, _) in per_container.items()},
                            on_container=lambda done, total: report("Scoring containers", done, total))

    history, top_g = model.dl_cfg["h"], model.dl_cfg["g"]
    alarm_above = model.anomaly_thr["M3_deeplog"]
    containers, miss_lines = [], {}
    for number, verdict in enumerate(job["containers"], 1):
        report("Checking event order", number, len(job["containers"]),
               {"Containers flagged": len(miss_lines), "Job failure probability": f"{job['job_p_failure']:.0%}"})
        name = verdict["container_id"]
        ids, owners = per_container[name]
        count, misses, top = deeplog_predict(model.deeplog, ids, history, top_g)
        flagged = count > alarm_above
        if flagged:
            miss_lines[name] = [owners[p] for p in misses]
        warned_at, warned_p = _early_warning(model, name, ids, owners, rows)
        novel = model.novelty.evidence(ids, model.templates, top=LISTED) if verdict["anomaly_flags"]["M0_novelty"] else []
        by_line: dict = {}  # a stack trace has several event types on one log line: show the line once
        for n in novel:
            line = owners[ids.index(n["event_id"])]
            by_line.setdefault(line, {"event_id": line, "template_id": n["event_id"],
                                      "template": n["template"], "count": n["count"]})
        containers.append({
            "container_id": name, "node": rows[owners[0]]["node"], "sequence_length": len(ids),
            "deeplog_unexpected": count, "deeplog_flagged": flagged,
            "detector_flags": verdict["anomaly_flags"], "detector_votes": verdict["anomaly_votes"],
            "failure_probability": verdict["p_failure"], "risk_level": verdict["risk_level"],
            "failure_type": verdict["failure_type"],
            "early_warning_at": warned_at, "early_warning_probability": round(warned_p, 4),
            "unexpected": _unexpected(model, misses, top, ids, owners, rows),
            "never_seen_in_normal": list(by_line.values()),
            "reasons": _reasons(verdict["top_features"], ids, owners),
        })
    containers.sort(key=lambda c: (not c["deeplog_flagged"], -c["failure_probability"], -c["deeplog_unexpected"]))
    return {
        "app_id": app_id,
        "job": {
            "risk_level": job["job_risk"], "failure_probability": job["job_p_failure"],
            "alarm_threshold": model.t_job, "failure_type": job["failure_type"],
            "failure_type_probabilities": job["failure_type_proba"],
        },
        "deeplog": {
            "history": history, "top_g": top_g, "alarm_above": alarm_above,
            "containers": len(containers), "containers_flagged": len(miss_lines),
        },
        "containers": containers,
        "miss_lines": miss_lines,  # used by the anomaly agent; not part of the API payload
    }


def verdict(analysis: dict) -> dict:
    """The suite's answer in the shape of the `classifier` field."""
    job, containers = analysis["job"], analysis["containers"]
    label = job["failure_type"] or "normal"
    votes: dict[str, int] = {}
    for container in containers:
        name = container["failure_type"] or "normal"
        votes[name] = votes.get(name, 0) + 1
    return {
        "status": "ok", "model_file": "deeplog.pt + trained LightGBM suite", "predicted_label": label,
        "probabilities": job["failure_type_probabilities"] if job["failure_type"] else {},
        "container_votes": votes,
        "note": "Label from the job-level model; probabilities are the share per failure type, given a failure.",
    }
