"""Fit the optional Isolation Forest on normal containers (hadoop_train + hadoop_test_normal).

    python -m app.ml.train_isoforest                writes app/ml/models/agent2_isoforest.joblib
"""
from __future__ import annotations

import argparse
from pathlib import Path

import joblib
from sklearn.ensemble import IsolationForest

from app.config import get_settings
from app.ml import features, loader
from app.utils.scenarios import raw_dir, split_ids


def train(data_dir: Path, out: Path, window_seconds: int = 30) -> int:
    normal = set()
    for name in ("hadoop_train", "hadoop_test_normal"):
        normal |= split_ids(data_dir / "hadoop_loghub" / name)
    logs = features.read_logs(raw_dir(data_dir))
    table = features.windows(logs, window_seconds, "container")
    healthy = table[[key in normal for key in zip(table["run_id"], table["container"])]]
    if healthy.empty:
        raise ValueError("No normal containers found. Check data/hadoop_loghub.")
    model = IsolationForest(n_estimators=200, contamination=0.02, random_state=0)
    model.fit(healthy[features.FEATURES].to_numpy())
    out.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({"model": model, "feature_names": features.FEATURES, "window_seconds": window_seconds}, out)
    return len(healthy)


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=settings.data_dir)
    parser.add_argument("--out", type=Path, default=settings.models_dir / loader.ISOFOREST)
    args = parser.parse_args()
    print(f"fitted on {train(args.data_dir, args.out, settings.window_seconds)} normal windows -> {args.out}")


if __name__ == "__main__":
    main()
