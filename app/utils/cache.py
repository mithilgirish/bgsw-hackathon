"""File helpers: input hashing and atomic writes (parsed Parquet, runtime log). Results are in app/store."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from collections.abc import Callable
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


def write_atomic(path: Path, write: Callable[[Path], object]) -> None:
    """Write to a private temporary file, then swap it in: readers never see a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=path.stem, suffix=".tmp")
    os.close(handle)
    temporary = Path(name)
    try:
        write(temporary)
        for attempt in range(10):
            try:
                os.replace(temporary, path)
                return
            except PermissionError:  # Windows: another thread has the target open
                if attempt == 9:
                    raise
                time.sleep(0.02)
    finally:
        temporary.unlink(missing_ok=True)


def write_json(path: Path, value) -> None:
    write_atomic(path, lambda temporary: temporary.write_text(json.dumps(value, default=str), encoding="utf-8"))
