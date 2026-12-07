"""File-based cache: parsed Parquet, finished results, decisions and runtime log. No database."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


def input_hash(files: list[Path], *extra: str) -> str:
    digest = hashlib.sha256()
    for path in files:
        info = path.stat()
        digest.update(f"{path.parent.name}/{path.name}:{info.st_size}:{info.st_mtime_ns};".encode())
    for item in extra:
        digest.update(item.encode())
    return digest.hexdigest()[:20]


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, default=str), encoding="utf-8")
    temporary.replace(path)
