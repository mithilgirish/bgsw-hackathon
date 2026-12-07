"""Wrapper around your pre-trained Agent 2 classifier.

Drop the file into app/ml/models/. A bare estimator works if its input can be recognised; to be
explicit, save a dict:

    {"model": estimator,
     "feature_mode": "event_counts" | "sequence" | "window",
     "feature_names": [...],          # column order the model was trained with
     "classes": [...],                # only if model.classes_ are numbers
     "window_seconds": 30,            # window mode only
     "include_stack_traces": False}   # id modes only, see below

The published files are inconsistent: the three hadoop_test_abnormal_<scenario> files skip
stack-trace lines (default here), while hadoop_train, hadoop_test_normal and hadoop_test_abnormal
include them. Set include_stack_traces=True if the model was trained on the latter.

Modes (one sample per container, except "window" which is one per container window):
  event_counts  how often each dataset template id occurs; names "E1", "E2", ... (or "1", "2", ...)
  sequence      the id sequence as text, "63 92 128 ...", for a text-vectoriser pipeline
  window        the seven columns in app/ml/features.FEATURES
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

from app.config import Settings
from app.ml import features, loader
from app.utils.event_ids import load_matcher

SCENARIOS = ["normal", "disk_full", "machine_down", "network_disconnection"]


def label_name(value, classes_override: list | None) -> str:
    """Map whatever the model calls a class to our scenario names."""
    if isinstance(value, (int, np.integer)):
        order = classes_override or SCENARIOS
        value = order[int(value)]
    text = str(value).strip().lower().replace(" ", "_").replace("-", "_")
    text = re.sub(r"^(hadoop_)?(test_)?(abnormal_)?", "", text) or "abnormal"
    return {"network_disconnect": "network_disconnection", "train": "normal", "test_normal": "normal"}.get(text, text)


def detect_mode(bundle: dict, template_count: int) -> str:
    if bundle.get("feature_mode"):
        return bundle["feature_mode"]
    model = bundle["model"]
    names = [str(n) for n in (bundle.get("feature_names") or getattr(model, "feature_names_in_", []))]
    if names and set(names) <= set(features.FEATURES):
        return "window"
    if names and all(re.fullmatch(r"[Ee]?\d+", n) for n in names):
        return "event_counts"
    first = model.steps[0][1] if hasattr(model, "steps") else None
    if first is not None and hasattr(first, "vocabulary_"):
        return "sequence"
    width = getattr(model, "n_features_in_", None)
    if width == len(features.FEATURES):
        return "window"
    if template_count and width in (template_count, template_count + 1):
        return "event_counts"
    raise ValueError(f"Cannot tell what input this model expects (n_features_in_={width}). "
                     "Save it as a dict with 'feature_mode' and 'feature_names' (see app/ml/classifier.py).")


def container_sequences(events: pd.DataFrame, templates_file: Path,
                        include_stack_traces: bool = False) -> dict[str, list[int]]:
    matcher = load_matcher(str(templates_file))
    if matcher is None:
        raise ValueError(f"Missing {templates_file.name} in data/hadoop_loghub.")
    sequences = {}
    for container, group in events.groupby("container_id", sort=True):
        ids = (matcher.id_of_line(line) for lines in group["physical_lines"]
               for line in (lines if include_stack_traces else lines[:1]))
        sequences[str(container)] = [i for i in ids if i is not None]
    return sequences


def build_input(bundle: dict, events: pd.DataFrame, settings: Settings) -> tuple[object, list[str]]:
    """Return (model input, container id of each row)."""
    templates_file = settings.data_dir / "hadoop_loghub" / "Hadoop_templates.csv"
    matcher = load_matcher(str(templates_file))
    model = bundle["model"]
    mode = detect_mode(bundle, len(matcher) if matcher else 0)
    names = bundle.get("feature_names")
    if names is None:
        names = list(getattr(model, "feature_names_in_", [])) or None

    if mode == "window":
        names = names or features.FEATURES
        table = features.windows(events, int(bundle.get("window_seconds", settings.window_seconds)), "container")
        matrix, owners = table[names], table["container"].astype(str).tolist()
    else:
        sequences = container_sequences(events, templates_file, bool(bundle.get("include_stack_traces", False)))
        owners = list(sequences)
        if mode == "sequence":
            return [" ".join(map(str, s)) for s in sequences.values()], owners
        if names is None:
            width = getattr(model, "n_features_in_", len(matcher))
            names = [str(i) for i in range(width)] if width == len(matcher) + 1 else [str(i) for i in range(1, width + 1)]
        ids = [int(str(n).lstrip("Ee")) for n in names]
        counts = [Counter(sequences[c]) for c in owners]
        matrix = pd.DataFrame([[c.get(i, 0) for i in ids] for c in counts], columns=[str(n) for n in names])
    return (matrix if hasattr(model, "feature_names_in_") else matrix.to_numpy()), owners


def predict_containers(bundle: dict, events: pd.DataFrame, settings: Settings) -> pd.DataFrame:
    """One row per container with a probability column per class."""
    model = bundle["model"]
    data, owners = build_input(bundle, events, settings)
    override = bundle.get("classes")
    if hasattr(model, "predict_proba"):
        names = [label_name(c, override) for c in model.classes_]
        proba = pd.DataFrame(model.predict_proba(data), columns=names)
    else:
        predicted = [label_name(v, override) for v in model.predict(data)]
        proba = pd.get_dummies(pd.Series(predicted)).astype(float)
    proba = proba.T.groupby(level=0).sum().T  # merge classes that map to the same name
    proba["container_id"] = owners
    if len(set(owners)) < len(owners):  # window mode: keep each container's most abnormal window
        score = 1 - proba.get("normal", pd.Series(0.0, index=proba.index))
        proba = proba.loc[score.groupby(proba["container_id"]).idxmax()]
    return proba.set_index("container_id")


def classify(events: pd.DataFrame, settings: Settings) -> dict:
    """Run-level verdict. A faulty run usually has many healthy containers, so abnormal votes decide."""
    bundle, description = loader.load_bundle(loader.classifier_path(settings.models_dir))
    empty = {"model_file": None, "predicted_label": None, "probabilities": {}, "container_votes": {}}
    if bundle is None:
        status = "error" if description.startswith("error") else "not_available"
        return {**empty, "status": status,
                "note": description if status == "error" else "No classifier in app/ml/models yet."}
    try:
        proba = predict_containers(bundle, events, settings)
    except Exception as error:
        return {**empty, "status": "error", "model_file": description, "note": f"{type(error).__name__}: {error}"[:400]}
    winners = proba.idxmax(axis=1)
    abnormal = proba[winners != "normal"].drop(columns="normal", errors="ignore")
    label = abnormal.sum().idxmax() if len(abnormal) else "normal"
    return {
        "status": "ok", "model_file": description, "predicted_label": str(label),
        "probabilities": {str(k): round(float(v), 4) for k, v in proba.mean().items()},
        "container_votes": {str(k): int(v) for k, v in winners.value_counts().items()},
        "note": "Probabilities are averaged over containers; the label comes from containers voted abnormal.",
    }
