"""The threshold baseline: problem lines per window. The trained early-warning model lives in the suite."""
from __future__ import annotations

import numpy as np
import pandas as pd

from app.config import Settings
from app.ml import features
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


def score_windows(events: pd.DataFrame, settings: Settings) -> pd.DataFrame:
    """Per-container window risk from the threshold baseline, with `score` (0-1, not a probability) and `alarm`."""
    alarm_threshold, _ = thresholds(settings)
    table = features.windows(events, settings.window_seconds, "container")
    raw = precursor_score(table)
    table["alarm"] = raw > alarm_threshold
    # A fixed 0-1 mapping so levels are comparable across runs. Not a probability.
    table["score"] = np.where(table["alarm"], np.minimum(0.55 + 0.03 * (raw - alarm_threshold), 0.85), 0.1 * raw)
    return table
