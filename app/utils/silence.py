"""Silent-task watchdog on parsed events: which attempt went quiet, where, and when that could first be known."""
from __future__ import annotations

import re
from datetime import timedelta
from typing import NamedTuple

import pandas as pd

from ml.watchdog import detect

# Twice the longest silence (58 s) seen in the normal applications that are not used in the demo.
THRESHOLD_SECONDS = 120
# Hadoop's mapreduce.task.timeout; these logs report "Timed out after 600 secs".
HADOOP_TIMEOUT_SECONDS = 600
ASSIGNED_RE = re.compile(r"TaskAttempt: \[(attempt_\w+)\] using containerId: \[?(container_\w+) on NM: \[([\w-]+)")


class _Line(NamedTuple):
    event_id: str
    timestamp: object
    message: str
    container_id: str


def silent_tasks(events: pd.DataFrame) -> list[dict]:
    """One entry per episode. `alarm_at` depends only on lines logged before it."""
    relevant = events[events["raw_message"].str.contains("attempt_|Created MRAppMaster", regex=True)]
    if relevant.empty:
        return []
    lines = [_Line(r.event_id, r.ts.to_pydatetime(), r.raw_message, r.container_id) for r in relevant.itertuples()]
    episodes = detect(lines, events["ts"].max().to_pydatetime(), THRESHOLD_SECONDS) or []
    assigned = {m[1]: (m[2], m[3].upper()) for line in lines if (m := ASSIGNED_RE.search(line.message))}
    master = dict(zip(events["event_id"], zip(events["container_id"], events["host_node"])))
    found = []
    for episode in episodes:
        container, node = assigned.get(episode.attempt_id) or master[episode.event_id]
        found.append({
            "attempt": episode.attempt_id, "event_id": episode.event_id, "container_id": container, "node": node,
            "last_seen": episode.last_seen, "alarm_at": episode.alarm_at,
            "times_out_at": episode.last_seen + timedelta(seconds=HADOOP_TIMEOUT_SECONDS),
            "silence_seconds": episode.silence_s,
        })
    return found
