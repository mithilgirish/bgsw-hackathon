"""Stats and metrics worker (runs in parallel with Agents 2 and 3)."""
from __future__ import annotations

import pandas as pd

from app.utils.progress import report


def stamp(value) -> str:
    return pd.Timestamp(value).isoformat(timespec="milliseconds")


def health_rows(events: pd.DataFrame, column: str) -> list[dict]:
    rows = []
    for name, group in events.groupby(column):
        errors, warns = int(group["is_error"].sum()), int(group["is_warn"].sum())
        serious = bool(group["is_critical"].any())
        level = "High" if serious else "Medium" if warns + errors > 5 else "Low"
        rows.append({"name": str(name), "events": len(group), "warns": warns, "errors": errors, "risk_level": level})
    return sorted(rows, key=lambda r: ({"High": 0, "Medium": 1, "Low": 2}[r["risk_level"]], -r["errors"], -r["warns"]))


def compute(events: pd.DataFrame, window_seconds: int) -> dict:
    report("Counting lines per window")
    bucket = events["ts"].dt.floor(f"{window_seconds}s")
    counts = pd.crosstab(bucket, events["level"])
    span = pd.date_range(counts.index.min(), counts.index.max(), freq=f"{window_seconds}s")
    counts = counts.reindex(span, fill_value=0)
    points = []
    for moment, row in counts.iterrows():
        points.append({"timestamp": stamp(moment), "total": int(row.sum()), "anomalous": False,
                       **{name: int(row.get(name.upper(), 0)) for name in ("info", "warn", "error", "fatal")}})
    report("Checking machine health", facts={"Time windows": len(points)})
    problem = events["is_warn"] | events["is_error"]
    components = (events.assign(problem=problem, name=events["component"].str.rsplit(".", n=1).str[-1])
                  .groupby("name").agg(count=("problem", "size"), problems=("problem", "sum"))
                  .sort_values(["problems", "count"], ascending=False).head(10))
    return {
        "window_seconds": window_seconds,
        "points": points,
        "top_components": [{"name": n, "count": int(r["count"]), "problems": int(r["problems"])}
                           for n, r in components.iterrows()],
        "node_health": health_rows(events, "host_node"),
        "service_health": health_rows(events, "service"),
    }
