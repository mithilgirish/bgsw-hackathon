"""Agent 1: raw Hadoop logs -> structured events. Stack traces stay with their parent line."""

import hashlib
import re
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from app.utils.templates import Templates
from contracts.schemas import Citation, DatasetProfile, NameCount, TimeRange

HEAD = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3}) (\w+) \[(.*?)\] (\S+?): (.*)$")
EXCEPTION = re.compile(r"\b(?:[a-z]\w*\.)+((?:[A-Z]\w*\$)*[A-Z]\w*(?:Exception|Error))\b")
EXIT_CODE = re.compile(r"[Ee]xit ?[Cc]ode(?: is|:|=)? ?(-?\d+)")
RESOURCE = re.compile(r"(?i)\bmsra-sa-\d+|\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?|\bblk_\d+(?:_\d+)?")
CATEGORY_PATTERNS = {
    "failure": re.compile(r"Transitioned from \w+ to FAIL|failed due to| - exited : "),
    "timeout": re.compile(r"Timed out|timed out|\w*TimeoutException"),
    "slow": re.compile(r"\bSlow \w+.*took \d+ ?ms|took \d+ms \(threshold"),
    "retry": re.compile(r"Retrying|[Ww]ill retry"),
    "restart": re.compile(r"Previous history file|Recovering task|[Rr]estart(?:ing|ed)\b"),
}
MAX_RAW_CHARS = 2000
LOG_FORMAT = "Log4j text: timestamp level [thread] class: message, with multi-line stack traces"


@dataclass(slots=True)
class LogEvent:
    event_id: str
    timestamp: datetime
    level: str
    thread: str
    component: str
    message: str
    raw_message: str
    app_id: str
    container_id: str
    template_id: int
    template_text: str
    exception_type: str | None
    error_code: str | None
    resource: str | None
    categories: tuple[str, ...]
    source_file: str
    line_no: int

    @property
    def is_significant(self) -> bool:
        return bool(self.categories)

    def citation(self) -> Citation:
        return Citation(
            event_id=self.event_id,
            timestamp=self.timestamp,
            level=self.level,
            raw_line=self.raw_message,
        )


@dataclass(slots=True)
class Parsed:
    app_id: str
    events: list[LogEvent]
    containers: int
    lines: int
    continuation_lines: int

    def profile(self, job_type: str) -> DatasetProfile:
        start, end = self.events[0].timestamp, self.events[-1].timestamp
        components = Counter(e.component for e in self.events).most_common(10)
        return DatasetProfile(
            application_id=self.app_id,
            job_type=job_type,
            log_format=LOG_FORMAT,
            containers=self.containers,
            lines=self.lines,
            events=len(self.events),
            continuation_lines=self.continuation_lines,
            time_range=TimeRange(start=start, end=end),
            duration_s=(end - start).total_seconds(),
            components=[NameCount(name=n, count=c) for n, c in components],
            levels=dict(Counter(e.level for e in self.events)),
        )


def parse_timestamp(text: str) -> datetime:
    return datetime.fromisoformat(text.replace(",", ".")).replace(tzinfo=UTC)


def categorise(level: str, text: str) -> tuple[str, ...]:
    found = []
    if level in ("ERROR", "FATAL"):
        found.append("error")
    elif level == "WARN":
        found.append("warning")
    found += [name for name, pattern in CATEGORY_PATTERNS.items() if pattern.search(text)]
    return tuple(found)


def _build(app_id: str, path: Path, line_no: int, head: re.Match, trace: list[str], templates):
    stamp, level, thread, logger, message = head.groups()
    full = "\n".join([head.string, *trace])
    exception = EXCEPTION.search(full)
    exit_code = EXIT_CODE.search(full)
    resource = RESOURCE.search(message)
    container = path.stem
    template_id, template_text = templates.match(message)
    categories = categorise(level, "\n".join([message, *trace[:3]]))
    # A second application-master attempt means the first one was restarted.
    attempt, number = container.split("_")[-2:]
    if number == "000001" and attempt != "01" and "Created MRAppMaster" in message:
        categories += ("restart",)
    return LogEvent(
        event_id=f"{container.removeprefix('container_')}:{line_no}",
        timestamp=parse_timestamp(stamp),
        level=level,
        thread=thread,
        component=logger.rsplit(".", 1)[-1],
        message=message,
        raw_message=full[:MAX_RAW_CHARS],
        app_id=app_id,
        container_id=container,
        template_id=template_id,
        template_text=template_text,
        exception_type=exception[1] if exception else None,
        error_code=f"exit {exit_code[1]}" if exit_code else (exception[1] if exception else None),
        resource=resource[0] if resource else None,
        categories=categories,
        source_file=path.name,
        line_no=line_no,
    )


def parse_file(app_id: str, path: Path, templates: Templates) -> tuple[list[LogEvent], int, int]:
    events: list[LogEvent] = []
    lines = continuation = 0
    head, start, trace = None, 0, []
    with path.open(encoding="utf-8", errors="replace") as handle:
        for lines, raw in enumerate(handle, 1):
            line = raw.rstrip("\r\n")
            if match := HEAD.match(line):
                if head:
                    events.append(_build(app_id, path, start, head, trace, templates))
                head, start, trace = match, lines, []
            else:
                continuation += 1
                if head:
                    trace.append(line)
    if head:
        events.append(_build(app_id, path, start, head, trace, templates))
    return events, lines, continuation


def ingest(app_dir: Path, templates: Templates, as_of: datetime | None = None) -> Parsed:
    """Parse every container log of one application, keeping only events up to `as_of`."""
    files = sorted(app_dir.glob("*.log"))
    if not files:
        raise FileNotFoundError(f"no logs for {app_dir.name}")
    events: list[LogEvent] = []
    lines = continuation = 0
    for path in files:
        file_events, file_lines, file_continuation = parse_file(app_dir.name, path, templates)
        events += file_events
        lines += file_lines
        continuation += file_continuation
    events.sort(key=lambda e: (e.timestamp, e.container_id, e.line_no))
    if as_of:
        events = [e for e in events if e.timestamp <= as_of]
    if not events:
        raise ValueError("no events at or before as_of")
    return Parsed(app_dir.name, events, len(files), lines, continuation)


def files_hash(app_dir: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(app_dir.glob("*.log")):
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


def write_parquet(parsed: Parsed, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    rows = [{**asdict(e), "is_significant": e.is_significant} for e in parsed.events]
    pq.write_table(pa.Table.from_pylist(rows), target)
