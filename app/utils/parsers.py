"""Raw Hadoop log -> structured events: multi-line merge, attribute extraction, Drain3 templates."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
from drain3 import TemplateMiner
from drain3.template_miner_config import TemplateMinerConfig

from app.ml.features import add_flags
from app.utils.progress import report
from app.utils.signals import primary_signal

LINE_RE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3})\s+(?P<level>TRACE|DEBUG|INFO|WARN|ERROR|FATAL)\s+"
    r"\[(?P<thread>.*?)\]\s+(?P<component>[\w.$-]+):\s?(?P<message>.*)$"
)
NODE_RE = re.compile(r"using containerId: \[?(container_\w+) on NM: \[([\w-]+)")
MASTER_RE = re.compile(r"Instantiated MRClientService at ([\w-]+)")  # the application master's own host
EXCEPTION_RE =re.compile(r"\b((?:[a-z][\w]*\.)+[A-Z][\w$]*(?:Exception|Error))\b")
MAX_TRACE_LINES = 40

SERVICE_RULES = [
    ("HDFS client", ("org.apache.hadoop.hdfs",)),
    ("IPC / network", ("org.apache.hadoop.ipc", "org.apache.hadoop.net")),
    ("Shuffle", ("org.apache.hadoop.mapreduce.task.reduce",)),
    ("Resource manager link", ("org.apache.hadoop.mapreduce.v2.app.rm", "org.apache.hadoop.yarn.client")),
    ("Application master", ("org.apache.hadoop.mapreduce.v2.app",)),
    ("Map/Reduce task", ("org.apache.hadoop.mapred", "org.apache.hadoop.mapreduce")),
    ("YARN", ("org.apache.hadoop.yarn",)),
]


def service_of(component: str) -> str:
    return next((name for name, prefixes in SERVICE_RULES if component.startswith(prefixes)), "Hadoop common")


def parse_file(path: Path) -> list[dict]:
    """Stream one container log. Continuation lines (stack traces) join the preceding event."""
    rows: list[dict] = []
    with path.open(encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            line = raw.rstrip("\r\n")
            if not line.strip():
                continue
            match = LINE_RE.match(line)
            if match:
                row = match.groupdict()
                row.update(app_id=path.parent.name, container_id=path.stem, raw_line=line, trace_lines=[],
                           line_no=len(rows))  # order in the file, which the sequence models were trained on
                rows.append(row)
            elif rows:
                rows[-1]["trace_lines"].append(line)
    return rows


def parse_files(paths: list[Path], workers: int = 8) -> pd.DataFrame:
    """Parse files in parallel threads, then enrich and template-mine in one pass."""
    rows, errors, warnings = [], 0, 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for number, chunk in enumerate(pool.map(parse_file, paths), 1):
            rows += chunk
            errors += sum(row["level"] in ("ERROR", "FATAL") for row in chunk)
            warnings += sum(row["level"] == "WARN" for row in chunk)
            report("Reading log files", number, len(paths),
                   {"Log events": len(rows), "Errors": errors, "Warnings": warnings})
    if not rows:
        raise ValueError("No parsable Hadoop log lines in the selected files.")
    rows.sort(key=lambda r: (r["ts"], r["container_id"]))

    nodes = {m[1]: m[2].upper() for r in rows if (m := NODE_RE.search(r["message"]))}
    nodes.update({r["container_id"]: m[1].upper() for r in rows if (m := MASTER_RE.search(r["message"]))})
    config = TemplateMinerConfig()
    config.profiling_enabled = False
    miner = TemplateMiner(config=config)

    for number, row in enumerate(rows, 1):
        trace = "\n".join(row["trace_lines"][:MAX_TRACE_LINES])
        text = f"{row['message']}\n{trace}"
        mined = miner.add_log_message(row["message"])
        row["event_id"] = f"E{number:06d}"
        row["trace"] = trace
        row["exception_type"] = (m[1] if (m := EXCEPTION_RE.search(text)) else None)
        row["template_id"] = mined["cluster_id"]
        row["signal"] = primary_signal(text)
        row["host_node"] = nodes.get(row["container_id"], "unknown")
        row["service"] = service_of(row["component"])
        row["physical_lines"] = [row["raw_line"], *row["trace_lines"]]
        if number % 200 == 0 or number == len(rows):
            report("Grouping templates", number, len(rows), {"Templates": len(miner.drain.clusters)})

    # Templates generalise as more lines arrive, so read the final text after the pass.
    templates = {c.cluster_id: c.get_template() for c in miner.drain.clusters}
    for row in rows:
        row["template_text"] = templates[row["template_id"]]
        wanted = row["template_text"].split()
        row["parameters"] = [word for word, slot in zip(row["message"].split(), wanted) if slot == "<*>"]
        del row["trace_lines"]

    events = pd.DataFrame(rows).rename(columns={"message": "raw_message"})
    events["ts"] = pd.to_datetime(events["ts"], format="%Y-%m-%d %H:%M:%S,%f")
    return add_flags(events)
