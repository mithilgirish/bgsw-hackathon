"""Agent 1 - Ingestion & Parsing (regex + Drain3, no model)."""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from app.utils.cache import write_atomic
from app.utils.metrics import stamp
from app.utils.parsers import parse_files
from app.utils.progress import report

PARQUET_COLUMNS = [
    "event_id", "ts", "level", "component", "service", "host_node", "app_id", "container_id", "template_id",
    "template_text", "parameters", "exception_type", "raw_message", "raw_line", "trace", "physical_lines", "signal",
    "line_no",
]


def run(files: list[Path], processed_file: Path) -> tuple[pd.DataFrame, dict]:
    events = parse_files(files)
    report("Saving events")
    table = events[PARQUET_COLUMNS].rename(columns={"ts": "timestamp"})
    write_atomic(processed_file, lambda temporary: table.to_parquet(temporary, index=False))
    summary = {
        "total_events": len(events),
        "containers": int(events["container_id"].nunique()),
        "templates": int(events["template_id"].nunique()),
        "nodes": sorted(events["host_node"].unique().tolist()),
        "services": sorted(events["service"].unique().tolist()),
        "time_start": stamp(events["ts"].min()),
        "time_end": stamp(events["ts"].max()),
        "error_count": int(events["is_error"].sum()),
        "warn_count": int(events["is_warn"].sum()),
    }
    return events, summary
