"""Phase 1.3.1 - time-to-failure (TTF) by trend extrapolation. Plain maths, never an LLM.

Backend (Agent 4) usage:

    from app.ml.ttf_forecaster import forecast_ttf
    result = forecast_ttf(problem_rates_so_far, window_seconds=30, threshold=t)

`t` is `ttf.threshold` in data/artifacts/evaluation_report.json.
The keys returned match `TTFForecast` in contracts/evaluation_schema.py.
"""
from __future__ import annotations

from collections.abc import Sequence

import numpy as np

LOOKBACK = 8
MIN_POINTS = 4
MAX_HORIZON_SECONDS = 3600


def _r_squared(actual: np.ndarray, fitted: np.ndarray) -> float:
    total = float(((actual - actual.mean()) ** 2).sum())
    if total == 0:
        return 0.0
    return max(0.0, 1.0 - float(((actual - fitted) ** 2).sum()) / total)


def _result(status: str, current: float | None, threshold: float, ttf: float | None = None,
            confidence: float = 0.0, method: str | None = None, slope: float | None = None) -> dict:
    return {
        "status": status,
        "ttf_seconds": None if ttf is None else round(float(ttf), 1),
        "confidence": round(float(confidence), 3),
        "method": method,
        "current_value": None if current is None else round(float(current), 4),
        "threshold": round(float(threshold), 4),
        "slope_per_second": None if slope is None else float(slope),
    }


def forecast_ttf(values: Sequence[float], window_seconds: float, threshold: float,
                 lookback: int = LOOKBACK, max_horizon_seconds: float = MAX_HORIZON_SECONDS) -> dict:
    """Estimate seconds until `values` (one per window, oldest first, none from the future)
    reaches `threshold`.

    status:
      forecast            ttf_seconds is the estimate
      threshold_exceeded  already there (ttf_seconds = 0)
      no_upward_trend     flat or falling: no estimate
      beyond_horizon      rising too slowly to matter
      insufficient_data   fewer than MIN_POINTS windows

    `confidence` is a 0-1 heuristic (fit quality x how much of the lookback has signal).
    It is NOT a calibrated probability.
    """
    if window_seconds <= 0 or threshold <= 0:
        raise ValueError("window_seconds and threshold must be positive")
    series = np.asarray(values, dtype=float)
    series = series[np.isfinite(series)]
    current = float(series[-1]) if len(series) else None
    if current is not None and current >= threshold:
        return _result("threshold_exceeded", current, threshold, ttf=0.0, confidence=1.0)
    if len(series) < MIN_POINTS:
        return _result("insufficient_data", current, threshold)

    recent = series[-lookback:]
    x = np.arange(len(recent), dtype=float) * window_seconds
    now = x[-1]
    candidates = []  # (r2, method, seconds_to_threshold, slope_now)

    slope, intercept = np.polyfit(x, recent, 1)
    if slope > 1e-12:
        eta = (threshold - intercept) / slope - now
        candidates.append((_r_squared(recent, slope * x + intercept), "linear", eta, slope))

    # Exponential: log(1 + y) is linear in time. Safe for zeros.
    growth, offset = np.polyfit(x, np.log1p(np.clip(recent, 0, None)), 1)
    if growth > 1e-12:
        fitted = np.expm1(growth * x + offset)
        eta = (np.log1p(threshold) - offset) / growth - now
        candidates.append((_r_squared(recent, fitted), "exponential", eta, growth * (fitted[-1] + 1)))

    # A trend needs at least two non-zero windows; one blip is not a trend.
    support = int((recent > 0).sum())
    if not candidates or support < 2:
        return _result("no_upward_trend", current, threshold)

    r2, method, eta, slope_now = max(candidates, key=lambda c: c[0])
    eta = max(0.0, float(eta))
    confidence = r2 * min(1.0, support / 4) * min(1.0, len(recent) / lookback)
    if eta > max_horizon_seconds:
        return _result("beyond_horizon", current, threshold, method=method, slope=slope_now)
    return _result("forecast", current, threshold, ttf=eta, confidence=confidence,
                   method=method, slope=slope_now)
