"""Metrics worker: volume, error rate and log-derived proxies. CPU and memory are not logged."""

from collections import defaultdict
from datetime import datetime, timedelta

from app.agents.ingestion import Parsed
from contracts.schemas import MetricPoint, MetricSeries
from ml.watchdog import TRANSITION

BUCKET_S = 30


def compute_metrics(parsed: Parsed) -> list[MetricSeries]:
    start = parsed.events[0].timestamp
    last = int((parsed.events[-1].timestamp - start).total_seconds() // BUCKET_S)

    def bucket(moment: datetime) -> int:
        return int((moment - start).total_seconds() // BUCKET_S)

    volume, errors, warnings, launched, started = ([0.0] * (last + 1) for _ in range(5))
    durations: dict[int, list[float]] = defaultdict(list)
    running: dict[str, datetime] = {}
    containers: set[str] = set()
    for event in parsed.events:
        index = bucket(event.timestamp)
        volume[index] += 1
        errors[index] += event.level in ("ERROR", "FATAL")
        warnings[index] += event.level == "WARN"
        if event.container_id not in containers:
            containers.add(event.container_id)
            launched[index] += 1
        if change := TRANSITION.search(event.message):
            attempt, source, target = change.groups()
            if target == "RUNNING":
                running[attempt] = event.timestamp
                started[index] += 1
            elif source == "RUNNING" and attempt in running:
                durations[index].append(
                    (event.timestamp - running.pop(attempt)).total_seconds()
                )

    def points(values: dict[int, float] | list[float]) -> list[MetricPoint]:
        items = values.items() if isinstance(values, dict) else enumerate(values)
        return [
            MetricPoint(t=start + timedelta(seconds=i * BUCKET_S), value=round(v, 4))
            for i, v in items
        ]

    def series(name, unit, source, values) -> MetricSeries:
        return MetricSeries(name=name, unit=unit, source=source, points=points(values))

    rate = [(errors[i] + warnings[i]) / volume[i] if volume[i] else 0.0 for i in range(last + 1)]
    latency = {i: sum(v) / len(v) for i, v in sorted(durations.items())}
    return [
        series("log_volume", "events", "direct", volume),
        series("error_count", "events", "direct", errors),
        series("warn_count", "events", "direct", warnings),
        series("alert_rate", "ratio", "direct", rate),
        series("task_attempts_started", "attempts", "log_derived", started),
        series("containers_started", "containers", "log_derived", launched),
        series("task_duration_mean", "seconds", "log_derived", latency),
        series("cpu_utilisation", "percent", "unavailable", []),
        series("memory_utilisation", "percent", "unavailable", []),
    ]
