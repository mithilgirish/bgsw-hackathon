"""Safe model loading from app/ml/models. A missing or broken model never stops the pipeline.

joblib files can run code when loaded: only put models your own team produced in that folder.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import joblib

CLASSIFIER = "agent2_classifier.joblib"
ISOFOREST = "agent2_isoforest.joblib"
EARLY_WARNING = "agent4_early_warning.joblib"


def classifier_path(models_dir: Path) -> Path | None:
    """CLASSIFIER_PATH, else agent2_classifier.joblib, else the only other model file in the folder."""
    explicit = os.getenv("CLASSIFIER_PATH", "").strip()
    if explicit:
        return Path(explicit) if Path(explicit).is_file() else None
    if (models_dir / CLASSIFIER).is_file():
        return models_dir / CLASSIFIER
    others = [p for p in sorted(models_dir.glob("*")) if p.suffix in (".joblib", ".pkl")
              and p.name not in (ISOFOREST, EARLY_WARNING)]
    return others[0] if len(others) == 1 else None


@lru_cache(maxsize=8)
def _load(path: str, modified: int) -> dict:
    loaded = joblib.load(path)
    return loaded if isinstance(loaded, dict) else {"model": loaded}


def load_bundle(path: Path | None) -> tuple[dict | None, str]:
    """Return (bundle, description). Reloads automatically when the file changes."""
    if path is None or not path.is_file():
        return None, "not found"
    try:
        bundle = _load(str(path), path.stat().st_mtime_ns)
        if "model" not in bundle:
            return None, f"error: {path.name} is a dict without a 'model' key"
        return bundle, path.name
    except Exception as error:  # version mismatch, missing library, corrupt file
        return None, f"error: {type(error).__name__}: {error}"[:300]
