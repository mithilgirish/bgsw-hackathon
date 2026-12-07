"""Agent 2: silent tasks, alert spikes and error patterns that normal runs never produced."""

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from app.agents.ingestion import LogEvent, Parsed
from app.config import contract
from contracts.schemas import Anomaly, Incident
from ml.features import ALERT_LEVELS, windows
from ml.watchdog import SilentEpisode, detect

RANK = {"Low": 0, "Medium": 1, "High": 2}
MAX_EVIDENCE = 5
MIN_SPIKE = 5  # never call fewer alerts than this per window a spike
GROUP_GAP_S = 60
INCIDENT_GAP_S = 120


@dataclass(frozen=True)
class Baseline:
    version: str
    alerts_per_window_p99: float
    normal_alert_templates: frozenset[int] | None


STUB_BASELINE = Baseline("stub", MIN_SPIKE, None)


def load_baseline(path: Path) -> Baseline:
    if not path.exists():
        return STUB_BASELINE
    data = json.loads(path.read_text())
    return Baseline(
        data["version"],
        data["alerts_per_window_p99"],
        frozenset(data["normal_alert_templates"]),
    )


@dataclass
class AnomalyResult:
    anomalies: list[Anomaly]
    incidents: list[Incident]
    watchdog_available: bool


def _anomaly(kind, component, start, end, observed, baseline, severity, text, events):
    shown = events[:MAX_EVIDENCE]
    return Anomaly(
        id="", kind=kind, component=component, window_start=start, window_end=end,
        observed=observed, baseline=baseline, severity=severity, description=text,
        event_ids=[e.event_id for e in shown], citations=[e.citation() for e in shown],
    )


def silent_tasks(parsed: Parsed, now: datetime) -> tuple[list[Anomaly], bool]:
    limits = contract("feature_spec.json")["watchdog"]
    episodes = detect(parsed.events, now, limits["medium_after_s"])
    if episodes is None:
        return [], False
    by_id = {e.event_id: e for e in parsed.events}
    groups: list[list[SilentEpisode]] = []
    for episode in episodes:
        previous = groups[-1][-1] if groups else None
        if previous and (episode.alarm_at - previous.alarm_at).total_seconds() <= GROUP_GAP_S:
            groups[-1].append(episode)
        else:
            groups.append([episode])
    found = []
    for group in groups:
        longest = max(e.silence_s for e in group)
        kinds = {"ReduceTask" if "_r_" in e.attempt_id else "MapTask" for e in group}
        still = sum(e.ongoing for e in group)
        text = f"{len(group)} task attempt(s) stopped reporting progress for up to {longest:.0f}s"
        if still:
            text += f"; {still} still silent"
        found.append(_anomaly(
            "silent_task", "/".join(sorted(kinds)), group[0].alarm_at,
            max(e.last_seen + timedelta(seconds=e.silence_s) for e in group),
            round(longest, 1), limits["medium_after_s"],
            "High" if longest >= limits["high_after_s"] else "Medium",
            text, [by_id[e.event_id] for e in group],
        ))
    return found, True


def alert_spikes(parsed: Parsed, now: datetime, baseline: Baseline) -> list[Anomaly]:
    spec = contract("feature_spec.json")
    alerts = [e for e in parsed.events if e.level in ALERT_LEVELS]
    threshold = max(baseline.alerts_per_window_p99, MIN_SPIKE)
    spans: list[list] = []  # [start, end, peak, low, high]
    for start, end, low, high in windows(
        [e.timestamp for e in alerts], parsed.events[0].timestamp, now,
        spec["window_seconds"], spec["stride_seconds"],
    ):
        if high - low <= threshold:
            continue
        if spans and start <= spans[-1][1]:
            spans[-1][1:] = [end, max(spans[-1][2], high - low), spans[-1][3], high]
        else:
            spans.append([start, end, high - low, low, high])
    found = []
    for start, end, peak, low, high in spans:
        events = alerts[low:high]
        component = max({e.component for e in events},
                        key=lambda c: sum(e.component == c for e in events))
        found.append(_anomaly(
            "error_spike", component, start, end, peak, threshold,
            "Medium",
            f"{peak} warnings/errors in {spec['window_seconds']}s (normal p99 is {threshold:g})",
            events,
        ))
    return found


def error_patterns(parsed: Parsed, baseline: Baseline) -> list[Anomaly]:
    fatal: list[LogEvent] = []
    novel: dict[tuple[str, int], list[LogEvent]] = defaultdict(list)
    for event in parsed.events:
        if event.level == "FATAL":
            fatal.append(event)
        elif event.level in ALERT_LEVELS and baseline.normal_alert_templates is not None:
            if event.template_id not in baseline.normal_alert_templates:
                novel[(event.component, event.template_id)].append(event)
    found = []
    if fatal:
        found.append(_anomaly(
            "fatal", fatal[0].component, fatal[0].timestamp, fatal[-1].timestamp,
            len(fatal), 0, "High", f"{len(fatal)} FATAL event(s): {fatal[0].message[:120]}", fatal,
        ))
    for (component, _), events in novel.items():
        errors = any(e.level == "ERROR" for e in events)
        found.append(_anomaly(
            "new_error_pattern", component, events[0].timestamp, events[-1].timestamp,
            len(events), 0, "Medium" if errors else "Low",
            f"Not seen in normal runs ({len(events)}x): {events[0].message[:120]}", events,
        ))
    return found


def cluster_incidents(anomalies: list[Anomaly]) -> list[Incident]:
    """Anomalies close in time become one incident. Low severity alone raises none."""
    clusters: list[list[Anomaly]] = []
    end: datetime | None = None
    for anomaly in sorted((a for a in anomalies if a.severity != "Low"),
                          key=lambda a: a.window_start):
        if end and (anomaly.window_start - end).total_seconds() <= INCIDENT_GAP_S:
            clusters[-1].append(anomaly)
            end = max(end, anomaly.window_end)
        else:
            clusters.append([anomaly])
            end = anomaly.window_end
    incidents = []
    for number, group in enumerate(clusters, 1):
        worst = max(group, key=lambda a: RANK[a.severity])
        incidents.append(Incident(
            id=f"inc-{number}", title=worst.description, component=worst.component,
            window_start=group[0].window_start,
            window_end=max(a.window_end for a in group),
            risk=worst.severity, anomaly_ids=[a.id for a in group],
        ))
    return incidents


def detect_anomalies(parsed: Parsed, now: datetime, baseline: Baseline) -> AnomalyResult:
    silent, available = silent_tasks(parsed, now)
    found = silent + alert_spikes(parsed, now, baseline) + error_patterns(parsed, baseline)
    found.sort(key=lambda a: (-RANK[a.severity], a.window_start))
    for number, anomaly in enumerate(found, 1):
        anomaly.id = f"an-{number}"
    return AnomalyResult(found, cluster_incidents(found), available)
