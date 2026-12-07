"""Day 1 summary: patterns, top anomalies, affected components, early signals. No LLM."""

from collections import Counter

from app.agents.anomaly import AnomalyResult
from app.agents.ingestion import Parsed
from contracts.schemas import Findings, TimelineEvent
from ml.features import ALERT_LEVELS

MAX_TIMELINE = 500


def summarise(parsed: Parsed, result: AnomalyResult) -> Findings:
    alerts = [e for e in parsed.events if e.level in ALERT_LEVELS]
    top = Counter((e.level, e.component, e.template_text) for e in alerts).most_common(5)
    patterns = [f"{n}x {level} {component}: {text[:140]}" for (level, component, text), n in top]
    patterns.append(
        f"{parsed.continuation_lines / parsed.lines:.0%} of lines are stack-trace continuations"
    )

    signals = []
    first_error = next((e for e in parsed.events if e.level in ("ERROR", "FATAL")), None)
    silent = sorted(
        (a for a in result.anomalies if a.kind == "silent_task"), key=lambda a: a.window_start
    )
    if silent:
        alarm = silent[0].window_start
        text = f"First silent-task alarm at {alarm:%H:%M:%S}: {silent[0].description}"
        if first_error and first_error.timestamp > alarm:
            lead = (first_error.timestamp - alarm).total_seconds()
            text += f". That is {lead:.0f}s before the first ERROR line"
        elif first_error is None:
            text += ". No ERROR line has appeared"
        signals.append(text)
    elif not result.watchdog_available:
        signals.append("Silent-task watchdog unavailable: no application-master log")
    spikes = [a for a in result.anomalies if a.kind == "error_spike"]
    if spikes:
        first = min(spikes, key=lambda a: a.window_start)
        signals.append(f"Alert spike from {first.window_start:%H:%M:%S}: {first.description}")

    return Findings(
        key_patterns=patterns,
        top_anomalies=[a.id for a in result.anomalies[:5]],
        affected_components=list(dict.fromkeys(a.component for a in result.anomalies))[:10],
        early_signals=signals,
    )


def timeline(parsed: Parsed) -> list[TimelineEvent]:
    """Key events in time order. Errors and failures are kept first when trimming."""
    significant = [e for e in parsed.events if set(e.categories) - {"retry"}]
    if len(significant) > MAX_TIMELINE:
        serious = {"error", "failure", "timeout", "restart"}
        significant = sorted(significant, key=lambda e: not serious & set(e.categories))
        significant = sorted(significant[:MAX_TIMELINE], key=lambda e: e.timestamp)
    return [
        TimelineEvent(
            event_id=e.event_id, timestamp=e.timestamp, level=e.level, component=e.component,
            container_id=e.container_id, categories=list(e.categories), message=e.message[:300],
        )
        for e in significant
    ]
