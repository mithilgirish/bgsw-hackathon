"""Fit Drain3 and the normal baseline on training applications only (demo apps are excluded).

Usage: uv run python -m ml.build_baseline
"""

import json
import math
from pathlib import Path

from drain3 import TemplateMiner
from drain3.file_persistence import FilePersistence

from app.agents.ingestion import ingest
from app.config import contract, get_settings
from app.utils.templates import Templates, miner_config
from ml.features import ALERT_LEVELS, windows


def read_labels(path: Path) -> dict[str, str]:
    labels: dict[str, str] = {}
    current = ""
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if line.startswith("+"):
            labels[line[1:].strip()] = current
        elif line.endswith(":"):
            current = line[:-1].lower().replace(" ", "_")
    return labels


def main() -> None:
    settings, spec = get_settings(), contract("feature_spec.json")
    held_out = set(contract("splits.json")["demo"])
    labels = read_labels(settings.data_dir / "abnormal_label.txt")
    training = sorted(app for app in labels if app not in held_out)
    settings.artifacts_dir.mkdir(parents=True, exist_ok=True)
    state_file = settings.artifacts_dir / "drain3_state.bin"

    miner = TemplateMiner(config=miner_config())
    stub = Templates(None)
    for app in training:
        for event in ingest(settings.data_dir / app, stub).events:
            miner.add_log_message(event.message)
    miner.persistence_handler = FilePersistence(str(state_file))
    miner.save_state("fit")

    templates = Templates(state_file)
    normal = [app for app in training if labels[app] == "normal"]
    counts: list[int] = []
    alert_templates: set[int] = set()
    for app in normal:
        events = ingest(settings.data_dir / app, templates).events
        alerts = [e for e in events if e.level in ALERT_LEVELS]
        alert_templates.update(e.template_id for e in alerts)
        stamps = [e.timestamp for e in alerts]
        for _, _, low, high in windows(
            stamps, events[0].timestamp, events[-1].timestamp,
            spec["window_seconds"], spec["stride_seconds"],
        ):
            counts.append(high - low)
    counts.sort()
    baseline = {
        "version": f"baseline-{spec['version']}",
        "training_applications": len(training),
        "normal_applications": len(normal),
        "templates": len(miner.drain.clusters),
        "alerts_per_window_p99": counts[math.ceil(0.99 * len(counts)) - 1],
        "alerts_per_window_mean": round(sum(counts) / len(counts), 3),
        "normal_alert_templates": sorted(alert_templates),
    }
    (settings.artifacts_dir / "baseline.json").write_text(json.dumps(baseline, indent=2))
    print({k: v for k, v in baseline.items() if k != "normal_alert_templates"})


if __name__ == "__main__":
    main()
