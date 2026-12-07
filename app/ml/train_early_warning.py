"""Train Agent 4's early-warning model: "does a serious fault start within the next N windows?"

    python -m app.ml.train_early_warning            writes app/ml/models/agent4_early_warning.joblib

Only windows that END before a run's fault onset are used (no post-crash leakage). A quarter of the
runs are held out; the saved file lists the training runs so evaluate_all scores only unseen ones.

Check the printed scores before using the model: on the LogHub data held_out_pr_auc is barely above
random_guess_pr_auc and it raises no alarms on unseen runs, so the built-in baseline is more useful.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import joblib
import numpy as np
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import average_precision_score
from sklearn.model_selection import GroupKFold, StratifiedShuffleSplit

from app.config import get_settings
from app.ml import features, loader
from app.utils.scenarios import raw_dir

HORIZON_WINDOWS = 4


def training_table(logs, labels: dict, window_seconds: int):
    table = features.windows(logs, window_seconds, "container")
    onsets = logs[logs["is_critical"]].groupby("run_id")["seconds"].min()
    onset = table["run_id"].map(onsets)
    table = table[onset.isna() | (table["end_seconds"] <= onset)].copy()
    onset = table["run_id"].map(onsets)
    abnormal = table["run_id"].map(labels) != "normal"
    table["target"] = (abnormal & onset.notna()
                       & (onset - table["end_seconds"] <= HORIZON_WINDOWS * window_seconds)).astype(int)
    return table


def train(data_dir: Path, out: Path, window_seconds: int = 30) -> dict:
    logs = features.read_logs(raw_dir(data_dir))
    labels = features.read_labels(raw_dir(data_dir) / "abnormal_label.txt")
    table = training_table(logs, labels, window_seconds)

    runs = np.array(sorted(table["run_id"].unique()))
    strata = np.array([labels[r] for r in runs])
    split = StratifiedShuffleSplit(n_splits=1, test_size=0.25, random_state=0)
    train_index, test_index = next(split.split(runs, strata))
    seen = table[table["run_id"].isin(runs[train_index])]
    unseen = table[table["run_id"].isin(runs[test_index])]
    if seen["target"].nunique() < 2:
        raise ValueError("Training runs contain no 'failure soon' windows.")

    x, y = seen[features.FEATURES].to_numpy(), seen["target"].to_numpy()
    folds = list(GroupKFold(n_splits=min(5, seen["run_id"].nunique())).split(x, y, seen["run_id"]))
    forest = RandomForestClassifier(n_estimators=200, min_samples_leaf=5, random_state=0)
    model = CalibratedClassifierCV(forest, method="sigmoid", cv=folds).fit(x, y)

    proba = model.predict_proba(unseen[features.FEATURES].to_numpy())[:, 1]
    positives = unseen["target"].to_numpy()
    scores = {
        "held_out_runs": int(len(test_index)), "held_out_windows": int(len(unseen)),
        "held_out_pr_auc": round(float(average_precision_score(positives, proba)), 4) if positives.any() else None,
        "random_guess_pr_auc": round(float(positives.mean()), 4),
    }
    # Calibrated probabilities of a rare event are small, so alarm relative to the training base rate.
    threshold = round(float(max(2 * y.mean(), np.quantile(model.predict_proba(x)[:, 1], 0.95))), 4)
    out.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({"model": model, "feature_names": features.FEATURES, "window_seconds": window_seconds,
                 "unit": "container", "threshold": threshold, "calibrated": True,
                 "trained_on_runs": runs[train_index].tolist(), "scores": scores}, out)
    return {**scores, "alarm_threshold": threshold, "saved_to": str(out)}


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=settings.data_dir)
    parser.add_argument("--out", type=Path, default=settings.models_dir / loader.EARLY_WARNING)
    parser.add_argument("--window-seconds", type=int, default=settings.window_seconds)
    args = parser.parse_args()
    for key, value in train(args.data_dir, args.out, args.window_seconds).items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()
