"""Optional Isolation Forest (unsupervised score for unseen failure types)."""
from __future__ import annotations

import pandas as pd

from app.config import Settings
from app.ml import features, loader


def outlier_windows(events: pd.DataFrame, settings: Settings) -> set[tuple[str, int]]:
    """(container, window) pairs the forest isolates. Empty if no model."""
    bundle, _ = loader.load_bundle(settings.models_dir / loader.ISOFOREST)
    if bundle is None:
        return set()
    try:
        names = bundle.get("feature_names", features.FEATURES)
        table = features.windows(events, int(bundle.get("window_seconds", settings.window_seconds)), "container")
        flagged = table[bundle["model"].predict(table[names].to_numpy()) == -1]
        return set(zip(flagged["container"].astype(str), flagged["window"].astype(int)))
    except Exception:
        return set()
