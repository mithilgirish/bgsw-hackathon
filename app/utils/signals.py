"""Fault signatures: the one place that says which log text means what."""
from __future__ import annotations

import re
from functools import lru_cache

# name -> (severity weight 1-3, pattern)
SIGNALS: dict[str, tuple[int, str]] = {
    "disk_full": (3, r"No space left on device|not enough space on the disk|DiskErrorException|DiskOutOfSpace|could only be replicated to 0 nodes"),
    "memory_pressure": (3, r"OutOfMemoryError|beyond physical memory|beyond virtual memory|GC overhead"),
    "host_unreachable": (3, r"NoRouteToHostException|No route to host|UnknownHostException|unreachable network"),
    "rm_contact_lost": (3, r"ERROR IN CONTACTING RM|Could not contact RM"),
    "node_lost": (3, r"on a \*lost\* node|lost node|unusable node|Node lost"),
    "task_failed": (3, r"TaskAttempt Transitioned from \w+ to FAIL|Task failed|failed due to FSError"),
    "hdfs_pipeline": (2, r"Bad connect ack|createBlockOutputStream|Error Recovery for block|DataStreamer Exception|BlockMissingException|Failed to renew lease"),
    "shuffle_failure": (2, r"fetch failures|Failed to shuffle|Failed to fetch|copy failed|Too many fetch|ShuffleError"),
    "connect_retry": (2, r"Retrying connect to server|Failed to connect|ConnectException|Connection refused|Address change detected"),
    "socket_timeout": (2, r"SocketTimeoutException|ConnectTimeoutException|timed out"),
    "connection_reset": (2, r"Connection reset|forcibly closed|EOFException|Broken pipe"),
}
PATTERNS = {name: re.compile(pattern, re.I) for name, (_, pattern) in SIGNALS.items()}
WEIGHTS = {name: weight for name, (weight, _) in SIGNALS.items()}

# failure type -> how strongly each signature points at it
CAUSES: dict[str, dict[str, float]] = {
    "disk_full": {"disk_full": 10, "hdfs_pipeline": 0.5},
    "machine_down": {"node_lost": 6, "connect_retry": 1.5, "task_failed": 0.5, "hdfs_pipeline": 1, "connection_reset": 1},
    "network_disconnection": {"host_unreachable": 4, "rm_contact_lost": 3, "socket_timeout": 2, "connect_retry": 1, "shuffle_failure": 2},
    "memory_exhaustion": {"memory_pressure": 10},
}


@lru_cache(maxsize=50_000)  # floods repeat the same long stack trace hundreds of times
def primary_signal(text: str) -> str | None:
    """Most severe signature present (first in table order among equal weights)."""
    found = [name for name, pattern in PATTERNS.items() if pattern.search(text)]
    return max(found, key=WEIGHTS.get) if found else None


def rank_causes(counts: dict[str, int]) -> list[tuple[str, float]]:
    """Share of weighted evidence per failure type. Counts are square-root damped so floods do not dominate."""
    scores = {cause: sum(w * min(counts.get(s, 0), 50) ** 0.5 for s, w in support.items())
              for cause, support in CAUSES.items()}
    total = sum(scores.values())
    if not total:
        return []
    return sorted(((c, round(s / total, 3)) for c, s in scores.items() if s), key=lambda item: -item[1])
