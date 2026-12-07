"""Agent 4's early-warning scorer: the trained model if present, otherwise the threshold baseline."""
from __future__ import annotations

import numpy as np
import pandas as pd

from app.config import Settings
from app.ml import features, loader
from app.utils.cache import read_json

# Used until data/artifacts/evaluation_report.json provides measured values.
DEFAULT_ALARM_THRESHOLD = 2.0
DEFAULT_TTF_THRESHOLD = 0.0246


def thresholds(settings: Settings) -> tuple[float, float]:
    """(baseline alarm threshold, TTF failure threshold)."""
    report = read_json(settings.data_dir / "artifacts" / "evaluation_report.json", {}) or {}
    warning = report.get("early_warning", {})
    alarm = (warning.get("alarm_threshold") if warning.get("source") == "baseline_threshold" else None)
    return (alarm if alarm is not None else DEFAULT_ALARM_THRESHOLD,
            report.get("ttf", {}).get("threshold") or DEFAULT_TTF_THRESHOLD)


def precursor_score(table: pd.DataFrame) -> np.ndarray:
    return table[["warn_count", "error_count", "retry_count", "timeout_count"]].sum(axis=1).to_numpy(float)


def model_scores(bundle: dict, logs: pd.DataFrame, window_seconds: int) -> tuple[pd.DataFrame, float, dict]:
    window_seconds = int(bundle.get("window_seconds", window_seconds))
    unit = bundle.get("unit", "container")
    model = bundle["model"]
    names = list(bundle.get("feature_names") or getattr(model, "feature_names_in_", features.FEATURES))
    table = features.windows(logs, window_seconds, unit)
    missing = [n for n in names if n not in table]
    if missing:
        raise ValueError(f"Early-warning model expects unknown features: {missing}")
    inputs = table[names] if hasattr(model, "feature_names_in_") else table[names].to_numpy()
    table["score"] = model.predict_proba(inputs)[:, 1]
    threshold = float(bundle.get("threshold", 0.5))
    table["alarm"] = table["score"] >= threshold
    return table, threshold, {"unit": unit, "window_seconds": window_seconds}


def score_windows(events: pd.DataFrame, settings: Settings) -> dict:
    """Per-window risk. Returns {table, kind, window_seconds, unit, note}."""
    bundle, description = loader.load_bundle(settings.models_dir / loader.EARLY_WARNING)
    note = None
    if bundle is not None:
        try:
            table, _, info = model_scores(bundle, events, settings.window_seconds)
            kind = "calibrated" if bundle.get("calibrated", True) else "heuristic"
            return {"table": table, "kind": kind, "note": None, **info}
        except Exception as error:
            note = f"Early-warning model failed ({error}); used the baseline."
    elif description.startswith("error"):
        note = f"Early-warning model could not load ({description}); used the baseline."

    alarm_threshold, _ = thresholds(settings)
    table = features.windows(events, settings.window_seconds, "container")
    raw = precursor_score(table)
    table["alarm"] = raw > alarm_threshold
    # A fixed 0-1 mapping so levels are comparable across runs. Not a probability.
    table["score"] = np.where(table["alarm"], np.minimum(0.55 + 0.03 * (raw - alarm_threshold), 0.85), 0.1 * raw)
    return {"table": table, "kind": "heuristic", "unit": "container",
            "window_seconds": settings.window_seconds, "note": note}
