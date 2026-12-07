"""Silent-task watchdog: a RUNNING task attempt that stops reporting progress.

Causal by construction: the result at `now` depends only on events with timestamp <= now.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

PROGRESS = re.compile(r"Progress of TaskAttempt (attempt_\S+) is : ")
TRANSITION = re.compile(r"(attempt_\S+) TaskAttempt Transitioned from (\w+) to (\w+)")
MASTER_START = "Created MRAppMaster"
TERMINAL_PREFIXES = ("FAIL", "KILL", "SUCCESS")


class Event(Protocol):
    event_id: str
    timestamp: datetime
    message: str
    container_id: str


@dataclass(frozen=True, slots=True)
class SilentEpisode:
    attempt_id: str
    event_id: str  # last sign of life
    last_seen: datetime
    alarm_at: datetime
    silence_s: float
    ongoing: bool  # still silent at `now`


def _episode(
    attempt: str, seen: tuple[datetime, str], at: datetime, threshold_s: float, ongoing: bool
) -> list[SilentEpisode]:
    last_seen, event_id = seen
    silence = (at - last_seen).total_seconds()
    if silence <= threshold_s:
        return []
    alarm = last_seen + timedelta(seconds=threshold_s)
    return [SilentEpisode(attempt, event_id, last_seen, alarm, silence, ongoing)]


def detect(
    events: Sequence[Event], now: datetime, threshold_s: float
) -> list[SilentEpisode] | None:
    """Silent episodes longer than `threshold_s`. None if there is no application-master log."""
    visible = [e for e in events if e.timestamp <= now]
    masters: dict[str, datetime] = {}
    for event in visible:
        if MASTER_START in event.message:
            masters.setdefault(event.container_id, event.timestamp)
    if not masters:
        return None

    episodes: list[SilentEpisode] = []
    ordered = sorted(masters.items(), key=lambda item: item[1])
    for index, (container, _) in enumerate(ordered):
        # A newer master takes over, so the old one is judged only up to that moment.
        bound = ordered[index + 1][1] if index + 1 < len(ordered) else now
        running: dict[str, tuple[datetime, str]] = {}

        for event in visible:
            if event.container_id != container or event.timestamp > bound:
                continue
            if progress := PROGRESS.search(event.message):
                if (attempt := progress[1]) in running:
                    episodes += _episode(
                        attempt, running[attempt], event.timestamp, threshold_s, False
                    )
                    running[attempt] = (event.timestamp, event.event_id)
            elif change := TRANSITION.search(event.message):
                attempt, source, target = change.groups()
                if target == "RUNNING":
                    running[attempt] = (event.timestamp, event.event_id)
                elif attempt in running and (
                    source == "RUNNING" or target.startswith(TERMINAL_PREFIXES)
                ):
                    episodes += _episode(
                        attempt, running.pop(attempt), event.timestamp, threshold_s, False
                    )
        for attempt, seen in running.items():
            episodes += _episode(attempt, seen, bound, threshold_s, bound == now)
    return sorted(episodes, key=lambda e: e.alarm_at)
