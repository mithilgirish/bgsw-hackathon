"""Scenario catalogue built from the AECID split files plus the raw logs they point to."""
from __future__ import annotations

import re
from pathlib import Path

LIVE = "live"  # logs sent by a Hadoop node, not part of the dataset
APPLICATION_RE = re.compile(r"application_\d+_\d+")

SPLITS = {
    "disk_full": ("Disk full", ["hadoop_test_abnormal_disk_full"], "application_1445182159119_0004"),
    "machine_down": ("Machine down", ["hadoop_test_abnormal_machine_down"], "application_1445087491445_0002"),
    "network_disconnection": ("Network disconnection", ["hadoop_test_abnormal_network_disconnection"],
                              "application_1445175094696_0003"),
    # A quiet healthy run. Not all are: 4 of the 11 normal runs raise baseline alarms.
    "normal": ("Normal operation", ["hadoop_train", "hadoop_test_normal"], "application_1445182159119_0012"),
}


def split_ids(path: Path) -> set[tuple[str, str]]:
    """Each line is 'application/container,<template ids>'."""
    if not path.exists():
        return set()
    return {tuple(line.split(",", 1)[0].split("/", 1)) for line in path.read_text().splitlines() if line.strip()}


def raw_dir(data_dir: Path) -> Path:
    """data/raw/Hadoop, or data/raw/hadoop_loghub as AGENTS.md names it."""
    other = data_dir / "raw" / "hadoop_loghub"
    default = data_dir / "raw" / "Hadoop"
    return other if other.is_dir() and not default.is_dir() else default


def live_dir(data_dir: Path) -> Path:
    """data/live/raw/Hadoop/<application>/<container>.log, written by app/live/ingest.py."""
    return data_dir / "live" / "raw" / "Hadoop"


def live_applications(data_dir: Path) -> list[str]:
    root = live_dir(data_dir)
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if APPLICATION_RE.fullmatch(p.name) and any(p.glob("*.log")))


def catalogue(data_dir: Path) -> list[dict]:
    result = []
    for scenario_id, (label, files, preferred) in SPLITS.items():
        apps = sorted({app for name in files for app, _ in split_ids(data_dir / "hadoop_loghub" / name)
                       if (raw_dir(data_dir) / app).is_dir()})
        if apps:
            result.append({"id": scenario_id, "label": label, "application_ids": apps,
                           "default_application_id": preferred if preferred in apps else apps[0]})
    return result


def files_for(data_dir: Path, scenario_id: str, application_id: str | None) -> tuple[str, list[Path]]:
    """Resolve to the container logs of one application. Raises ValueError for anything unknown."""
    if scenario_id == LIVE:  # only names listed on disk are accepted, so no path can be smuggled in
        if application_id not in live_applications(data_dir):
            raise ValueError(f"No live logs for '{application_id}'.")
        return application_id, sorted((live_dir(data_dir) / application_id).glob("*.log"))
    entry = next((s for s in catalogue(data_dir) if s["id"] == scenario_id), None)
    if entry is None:
        raise ValueError(f"No data for scenario '{scenario_id}'. See README, section Data.")
    app = application_id or entry["default_application_id"]
    if app not in entry["application_ids"]:  # also blocks path traversal
        raise ValueError(f"'{app}' is not part of scenario '{scenario_id}'.")
    return app, sorted((raw_dir(data_dir) / app).glob("*.log"))
