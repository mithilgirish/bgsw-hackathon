"""Shared sliding-window features: the single definition used by training, evaluation and the live agents."""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

LINE_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3})\s+(TRACE|DEBUG|INFO|WARN|ERROR|FATAL)\s+"
    r"\[.*?\]\s+[\w.$-]+:\s?(.*)$"
)
RETRY_RE = r"(?i)retrying|retry attempt|Address change detected"
TIMEOUT_RE = r"(?i)timed out|TimeoutException|timeout exception"
# An ERROR line that also shows up around container clean-up, not a fault.
BENIGN_ERROR_RE = r"Container complete event for unknown container id"
CRITICAL_RE = r"TaskAttempt Transitioned from \w+ to FAIL|on a \*lost\* node"
ONSET_DEFINITION = (
    "First log line in a run that is FATAL, or an ERROR (except 'Container complete event for unknown "
    "container id'), or reports a task attempt failing or a lost node."
)
FEATURES = ["error_count", "warn_count", "error_rate_delta", "unique_templates",
            "retry_count", "timeout_count", "log_volume"]
LABELS = {"normal": "normal", "machine down": "machine_down",
          "network disconnection": "network_disconnection", "disk full": "disk_full"}


def read_labels(path: Path) -> dict[str, str]:
    labels, current = {}, None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        text = line.strip()
        if text.rstrip(":").lower() in LABELS:
            current = LABELS[text.rstrip(":").lower()]
        elif current and (found := re.search(r"application_\d+_\d+", text)):
            labels[found.group()] = current
    return labels


def read_logs(root: Path) -> pd.DataFrame:
    """One row per timestamped line (stack-trace continuation lines are skipped)."""
    rows = []
    for log in sorted(root.glob("application_*/*.log")):
        run_id, container = log.parent.name, log.stem
        with log.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if match := LINE_RE.match(line.rstrip("\r\n")):
                    rows.append((run_id, container, match[1], match[2], match[3]))
    if not rows:
        raise FileNotFoundError(f"No Hadoop log lines under {root}. See README, section Data.")
    logs = pd.DataFrame(rows, columns=["run_id", "container", "ts", "level", "message"])
    logs["ts"] = pd.to_datetime(logs["ts"], format="%Y-%m-%d %H:%M:%S,%f")
    logs["seconds"] = (logs["ts"] - logs.groupby("run_id")["ts"].transform("min")).dt.total_seconds()
    return _flags(logs).sort_values(["run_id", "seconds"], kind="stable").reset_index(drop=True)


def add_flags(events: pd.DataFrame) -> pd.DataFrame:
    """Give Agent 1's event table the same derived columns that training and evaluation use."""
    events = events.copy()
    events["run_id"], events["container"] = events["app_id"], events["container_id"]
    events["message"] = events["raw_message"]
    events["seconds"] = (events["ts"] - events.groupby("run_id")["ts"].transform("min")).dt.total_seconds()
    return _flags(events)


def _flags(logs: pd.DataFrame) -> pd.DataFrame:
    # Deliberately not the Drain3 template: this must be identical offline and online.
    logs["template"] = logs["message"].str.replace(r"\w*\d[\w.:/-]*", "<*>", regex=True)
    logs["is_error"] = logs["level"].isin(["ERROR", "FATAL"])
    logs["is_warn"] = logs["level"] == "WARN"
    logs["is_retry"] = logs["message"].str.contains(RETRY_RE, regex=True)
    logs["is_timeout"] = logs["message"].str.contains(TIMEOUT_RE, regex=True)
    benign = logs["message"].str.contains(BENIGN_ERROR_RE, regex=True)
    logs["is_critical"] = ((logs["level"] == "FATAL") | ((logs["level"] == "ERROR") & ~benign)
                           | logs["message"].str.contains(CRITICAL_RE, regex=True))
    return logs


def windows(logs: pd.DataFrame, window_seconds: int, unit: str) -> pd.DataFrame:
    """Counts per window. unit = "container" or "run". Windows are aligned to the run's start;
    `end_seconds` is the earliest moment the window's values are knowable."""
    keys = ["run_id", "container"] if unit == "container" else ["run_id"]
    table = logs.assign(window=(logs["seconds"] // window_seconds).astype(int))
    grouped = table.groupby([*keys, "window"], sort=False).agg(
        error_count=("is_error", "sum"), warn_count=("is_warn", "sum"),
        unique_templates=("template", "nunique"), retry_count=("is_retry", "sum"),
        timeout_count=("is_timeout", "sum"), log_volume=("level", "size"),
    ).reset_index()

    frames = []
    for key, group in grouped.groupby(keys, sort=False):
        group = group.set_index("window")
        span = pd.RangeIndex(group.index.min(), group.index.max() + 1, name="window")
        filled = group.drop(columns=keys).reindex(span, fill_value=0).reset_index()
        for name, value in zip(keys, key):
            filled[name] = value
        rate = filled["error_count"] / filled["log_volume"].clip(lower=1)
        filled["error_rate_delta"] = rate.diff().fillna(0.0)
        filled["problem_rate"] = (filled["error_count"] + filled["warn_count"]) / filled["log_volume"].clip(lower=1)
        filled["end_seconds"] = (filled["window"] + 1) * window_seconds
        frames.append(filled)
    return pd.concat(frames, ignore_index=True)
