"""Shared code for LogPulse training notebooks and inference.

Everything that must behave identically at training time and at inference time lives here:
feature extraction, the novelty detector and the DeepLog model.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import numpy as np

# --------------------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------------------

def project_root() -> Path:
    """Works whether a notebook runs from the project root or from notebooks/."""
    cwd = Path.cwd()
    return cwd.parent if cwd.name in ("notebooks", "src") else cwd


# --------------------------------------------------------------------------------------
# Templates
# --------------------------------------------------------------------------------------

ERROR_PAT = re.compile(
    r"error|exception|fail|retry|retrying|lost|refused|timeout|timed out|unable|"
    r"cannot|could not|not found|bad|abort|kill|disk|space|unhealthy|blacklist|"
    r"connection|unreachable|no route", re.I)


def load_templates(path) -> list[str]:
    """Line i (1-based) of the template file = event i."""
    return [l.rstrip("\n").rstrip(" ") for l in open(path, encoding="utf-8")]


def error_event_ids(templates: list[str]) -> set[int]:
    return {i + 1 for i, t in enumerate(templates) if ERROR_PAT.search(t)}


# --------------------------------------------------------------------------------------
# Feature extraction (container level)
# --------------------------------------------------------------------------------------

STAT_COLS = ["seq_len", "n_unique", "n_error_events", "error_ratio", "longest_run", "n_bigrams"]


def parse_seq(seq) -> list[int]:
    if isinstance(seq, str):
        return [int(x) for x in seq.split()]
    return [int(x) for x in seq]


def longest_run(s: list[int]) -> int:
    if not s:
        return 0
    best = cur = 1
    for a, b in zip(s, s[1:]):
        cur = cur + 1 if a == b else 1
        best = max(best, cur)
    return best


def seq_features(s: list[int], n_events: int, error_ids: set[int]) -> dict:
    """Bag-of-events counts E1..E{n_events} + sequence statistics."""
    c = Counter(s)
    f = {f"E{i}": c.get(i, 0) for i in range(1, n_events + 1)}
    n_err = sum(v for k, v in c.items() if k in error_ids)
    f.update({
        "seq_len": len(s),
        "n_unique": len(c),
        "n_error_events": n_err,
        "error_ratio": n_err / max(len(s), 1),
        "longest_run": longest_run(s),
        "n_bigrams": len(set(zip(s, s[1:]))),
    })
    return f


def prefix(s: list[int], frac: float, min_len: int = 5) -> list[int]:
    """First `frac` of a sequence (at least min_len events) — used for early warning."""
    k = max(min_len, int(round(len(s) * frac)))
    return s[: min(k, len(s))]


# --------------------------------------------------------------------------------------
# M0 — Novelty detector (events / bigrams never seen in normal runs)
# --------------------------------------------------------------------------------------

class NoveltyDetector:
    """Flags events and event-pairs (bigrams) never observed in normal training data."""

    def fit(self, normal_seqs):
        self.events = set()
        self.bigrams = set()
        for s in normal_seqs:
            self.events.update(s)
            self.bigrams.update(zip(s, s[1:]))
        return self

    def score(self, s) -> float:
        unseen_e = {e for e in s if e not in self.events}
        unseen_b = {b for b in zip(s, s[1:]) if b not in self.bigrams}
        return float(len(unseen_e) * 2 + len(unseen_b))   # unseen events weigh more

    def evidence(self, s, templates=None, top=5):
        cnt = Counter(e for e in s if e not in self.events)
        out = []
        for e, n in cnt.most_common(top):
            out.append({"event_id": int(e), "count": int(n), "reason": "never seen in normal runs",
                        "template": templates[e - 1] if templates and 0 < e <= len(templates) else None})
        return out

    def to_json(self):
        return {"events": sorted(int(e) for e in self.events),
                "bigrams": sorted([int(a), int(b)] for a, b in self.bigrams)}

    @classmethod
    def from_json(cls, d):
        m = cls()
        m.events = set(d["events"])
        m.bigrams = {tuple(b) for b in d["bigrams"]}
        return m


# --------------------------------------------------------------------------------------
# M3 — DeepLog (Du et al., CCS 2017): LSTM predicts the next event from the last h events
# --------------------------------------------------------------------------------------

def _torch():
    import torch  # imported lazily so the rest of the module works without torch
    return torch


def make_windows(s: list[int], h: int):
    """Left-pad with 0 so every event (including the first ones) gets a prediction."""
    padded = [0] * h + list(s)
    X = np.lib.stride_tricks.sliding_window_view(np.asarray(padded[:-1], dtype=np.int64), h)
    y = np.asarray(s, dtype=np.int64)
    return X, y


def build_deeplog(n_events: int, emb: int = 32, hidden: int = 64, layers: int = 2):
    torch = _torch()
    nn = torch.nn

    class DeepLog(nn.Module):
        def __init__(self):
            super().__init__()
            self.emb = nn.Embedding(n_events + 1, emb, padding_idx=0)   # 0 = padding
            self.lstm = nn.LSTM(emb, hidden, num_layers=layers, batch_first=True)
            self.out = nn.Linear(hidden, n_events + 1)

        def forward(self, x):
            o, _ = self.lstm(self.emb(x))
            return self.out(o[:, -1, :])

    return DeepLog()


def train_deeplog(seqs, n_events, h=10, epochs=25, batch_size=512, lr=3e-3, seed=42,
                  device=None, verbose=False):
    torch = _torch()
    torch.manual_seed(seed)
    np.random.seed(seed)
    device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    Xs, ys = zip(*(make_windows(s, h) for s in seqs))
    X = torch.from_numpy(np.concatenate(Xs))
    y = torch.from_numpy(np.concatenate(ys))
    model = build_deeplog(n_events).to(device)
    opt = torch.optim.Adam(model.parameters(), lr=lr)
    loss_fn = torch.nn.CrossEntropyLoss()
    n = len(X)
    for ep in range(epochs):
        model.train()
        perm = torch.randperm(n)
        tot = 0.0
        for i in range(0, n, batch_size):
            idx = perm[i:i + batch_size]
            xb, yb = X[idx].to(device), y[idx].to(device)
            opt.zero_grad()
            loss = loss_fn(model(xb), yb)
            loss.backward()
            opt.step()
            tot += loss.item() * len(idx)
        if verbose and (ep % 5 == 4 or ep == epochs - 1):
            print(f"  epoch {ep + 1:3d}  loss {tot / n:.4f}")
    model.eval()
    return model.cpu()


def deeplog_predict(model, s, h=10, g=5, batch_size=8192):
    """Returns (n_misses, miss_positions, topg_matrix). An event is a 'miss' if it is not
    among the g most likely next events given the previous h events."""
    torch = _torch()
    if len(s) == 0:
        return 0, [], np.zeros((0, g), dtype=np.int64)
    X, y = make_windows(s, h)
    tops = []
    with torch.no_grad():
        for i in range(0, len(X), batch_size):
            logits = model(torch.from_numpy(np.ascontiguousarray(X[i:i + batch_size])))
            tops.append(torch.topk(logits, g, dim=1).indices.numpy())
    top = np.concatenate(tops)
    miss = ~(top == y[:, None]).any(axis=1)
    return int(miss.sum()), np.flatnonzero(miss).tolist(), top


def deeplog_score(model, s, h=10, g=5) -> float:
    n_miss, _, _ = deeplog_predict(model, s, h, g)
    return float(n_miss)


def deeplog_evidence(model, s, templates=None, h=10, g=5, top=5):
    """First few unexpected events, with what the model expected instead."""
    _, pos, topg = deeplog_predict(model, s, h, g)
    out = []
    for p in pos[:top]:
        e = int(s[p])
        out.append({
            "position": int(p), "event_id": e,
            "template": templates[e - 1] if templates and 0 < e <= len(templates) else None,
            "expected_event_ids": [int(x) for x in topg[p] if x > 0][:3],
            "reason": "unexpected at this point of the sequence (DeepLog)",
        })
    return out


# --------------------------------------------------------------------------------------
# Small utilities
# --------------------------------------------------------------------------------------

def save_json(obj, path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2)


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)
