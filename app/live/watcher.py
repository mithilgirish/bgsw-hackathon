"""Watch live jobs: a cheap check every 30 s, and the full agent pipeline only when it finds something.

The check uses rules that only look at lines already logged, so it works on a log that is still growing:
  - fault signature: a High-severity known error (disk full, lost node, task failed, ...), see app/utils/signals.py
  - silent task: a running task attempt that has reported nothing for 120 s, see ml/watchdog.py
  - problem burst: more warnings, errors, retries and timeouts than the baseline threshold in two consecutive
    30 s windows of one container. One window alone false-alarms on 4 of 11 normal dataset runs.
Each finding is raised once. A job is analysed again only after a cooldown: as a new alert if something new
appeared, else, if it has alerted before and more lines arrived, to update that alert. An analysis of a log that
is still growing can name the wrong failure type (on early lines the models lean towards "machine down"), so the
alert follows the job until its log stops growing.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from app.config import Settings
from app.ml import early_warning, features
from app.utils.metrics import stamp
from app.utils.parsers import parse_files
from app.utils.scenarios import live_applications
from app.utils.signals import WEIGHTS
from app.utils.silence import silent_tasks

log = logging.getLogger("logpulse.live")
MAX_ALERTS = 50
Launch = Callable[[str], Awaitable[str]]  # application_id -> run_id of the full analysis


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def triggers(events: pd.DataFrame, settings: Settings) -> list[dict]:
    """Everything the check sees in one job so far, each with a stable key so it is raised only once."""
    found: list[dict] = []

    def line(row) -> dict:
        return {"node": str(row.host_node), "container_id": str(row.container_id), "log_time": stamp(row.ts),
                "event_line": str(row.raw_line)[:1000]}

    serious = events[events["signal"].map(lambda s: WEIGHTS.get(s, 0) == 3 if isinstance(s, str) else False)]
    for (signal, node), rows in serious.groupby(["signal", "host_node"], sort=False):
        first = next(rows.itertuples())
        found.append({"key": f"signature:{signal}@{node}", "kind": "fault_signature",
                      "detail": f"{signal.replace('_', ' ')} on {node}", **line(first)})

    by_id = events.set_index("event_id")
    for task in silent_tasks(events):
        row = by_id.loc[task["event_id"]]
        found.append({"key": f"silent:{task['attempt']}", "kind": "silent_task",
                      "detail": f"task {task['attempt']} silent for {task['silence_seconds']:.0f} s on {task['node']}",
                      "node": task["node"], "container_id": task["container_id"], "log_time": stamp(task["alarm_at"]),
                      "event_line": str(row["raw_line"])[:1000]})

    threshold, _ = early_warning.thresholds(settings)
    table = features.windows(events, settings.window_seconds, "container")
    table["alarm"] = early_warning.precursor_score(table) > threshold
    start = events["ts"].min()
    for container, windows in table.groupby("container", sort=False):
        windows = windows.sort_values("window")
        twice = windows["alarm"] & windows["alarm"].shift(1, fill_value=False)
        if twice.any():
            window = int(windows.loc[twice.idxmax(), "window"])
            begin = start + pd.Timedelta(seconds=window * settings.window_seconds)
            rows = events[(events["container_id"] == container) & (events["ts"] >= begin)
                          & (events["is_warn"] | events["is_error"] | events["is_retry"] | events["is_timeout"])]
            first = next(rows.itertuples())
            found.append({"key": f"burst:{container}", "kind": "problem_burst",
                          "detail": f"warnings and errors kept rising in {container} on {first.host_node}",
                          **line(first)})
    return sorted(found, key=lambda t: t["log_time"])


def scan(files: list[Path], settings: Settings) -> tuple[dict, list[dict]]:
    events = parse_files(files)
    summary = {"containers": int(events["container_id"].nunique()), "lines": sum(len(e) for e in events["physical_lines"]),
               "first_log_time": stamp(events["ts"].min()), "last_log_time": stamp(events["ts"].max())}
    return summary, triggers(events, settings)


@dataclass
class Job:
    signature: tuple = ()
    summary: dict = field(default_factory=dict)
    last_received: str = ""
    seen: set[str] = field(default_factory=set)
    pending: list[dict] = field(default_factory=list)
    last_launch: float | None = None
    analysed: tuple = ()  # the files' signature at the last analysis
    alert: dict | None = None  # the latest alert, updated while the job keeps logging
    alerts: int = 0


class Watcher:
    def __init__(self, settings: Settings, launch: Launch, check_seconds: int, cooldown_seconds: int):
        self.settings, self.launch = settings, launch
        self.check_seconds, self.cooldown_seconds = check_seconds, cooldown_seconds
        self.jobs: dict[str, Job] = {}
        self.alerts: list[dict] = []
        self.changed = asyncio.Event()
        self.detecting = True  # off: logs are still received, and checked as soon as it is back on
        self.wake = asyncio.Event()

    def detect(self, on: bool) -> None:
        if on != self.detecting:
            log.warning("Live detection switched %s", "on" if on else "off")
        self.detecting = on
        self.wake.set()  # back on: check now rather than at the next tick

    async def run(self) -> None:
        while True:
            if self.detecting:
                try:
                    await self.check()
                except Exception:  # one bad check must not stop watching
                    log.exception("live check failed")
            self.wake.clear()
            try:
                await asyncio.wait_for(self.wake.wait(), self.check_seconds)
            except TimeoutError:
                pass

    async def check(self) -> None:
        for application in live_applications(self.settings.data_dir):
            files = sorted((self.settings.live_dir / application).glob("*.log"))
            stats = [path.stat() for path in files]
            signature = tuple((p.name, s.st_size, s.st_mtime_ns) for p, s in zip(files, stats))
            job = self.jobs.setdefault(application, Job())
            if signature != job.signature:
                job.signature = signature
                job.last_received = datetime.fromtimestamp(max(s.st_mtime for s in stats), UTC).isoformat(
                    timespec="seconds")
                try:
                    job.summary, found = await asyncio.to_thread(scan, files, self.settings)
                except ValueError:  # no complete log line yet
                    continue
                fresh = [t for t in found if t["key"] not in job.seen]
                job.seen.update(t["key"] for t in fresh)
                job.pending += fresh
                self.changed.set()
            cooled = job.last_launch is None or time.monotonic() - job.last_launch >= self.cooldown_seconds
            if job.pending and cooled:
                await self.raise_alert(application, job)
            elif job.alert and cooled and job.signature != job.analysed:
                await self.update_alert(application, job)

    async def raise_alert(self, application: str, job: Job) -> None:
        run_id = await self.launch(application)
        reasons = [{k: v for k, v in t.items() if k != "key"} for t in job.pending]
        job.alert = {"id": uuid.uuid4().hex[:12], "application_id": application, "raised_at": now(),
                     "triggers": reasons, "run_id": run_id}
        self.alerts.insert(0, job.alert)
        del self.alerts[MAX_ALERTS:]
        log.warning("Live alert for %s: %s", application, "; ".join(t["detail"] for t in reasons))
        job.pending, job.last_launch, job.alerts = [], time.monotonic(), job.alerts + 1
        job.analysed = job.signature
        self.changed.set()

    async def update_alert(self, application: str, job: Job) -> None:
        """Analyse again with the lines that arrived since. A new dict, so no stale analysis state carries over."""
        run_id = await self.launch(application)
        fresh = {k: job.alert[k] for k in ("id", "application_id", "raised_at", "triggers")} | {"run_id": run_id}
        self.alerts = [fresh if alert is job.alert else alert for alert in self.alerts]
        job.alert, job.last_launch, job.analysed = fresh, time.monotonic(), job.signature
        self.changed.set()

    def applications(self) -> list[dict]:
        return [{"application_id": app, **job.summary, "last_received": job.last_received, "alerts": job.alerts}
                for app, job in sorted(self.jobs.items()) if job.summary]
