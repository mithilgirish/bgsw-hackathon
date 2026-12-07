"""LogPulse inference — one class the backend and the agents call.

    from logpulse_inference import LogPulsePredictor
    p = LogPulsePredictor("models", "data/raw/templates/Hadoop_templates.csv")
    p.analyze_container("application_x/container_x_01_000002", [63, 92, 128, ...])
    p.analyze_job("application_x", {"application_x/container_x_01_000001": [...], ...})

All outputs are plain JSON-serialisable dicts (see Plan.md §10 for the contract).
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from logpulse_common import (NoveltyDetector, build_deeplog, deeplog_predict, error_event_ids,  # noqa: E402
                             load_json, load_templates, seq_features)

MAX_EVENTS = 200_000          # input guard: reject absurdly long sequences

RECOMMENDATIONS = {
    "disk_full": [
        "Free disk space on the affected NodeManager hosts (yarn.nodemanager.local-dirs and log-dirs).",
        "Clean up old application logs / intermediate map outputs; enable YARN log aggregation with retention.",
        "Lower yarn.nodemanager.disk-health-checker.max-disk-utilization-per-disk-percentage so full disks are marked unhealthy early.",
        "Re-run the failed task attempts after space is freed; add disk-usage alerts at ~85%.",
    ],
    "machine_down": [
        "Check NodeManager heartbeats in the ResourceManager UI and confirm which host is lost.",
        "Blacklist / decommission the failed node so new attempts are not scheduled there.",
        "Let MapReduce re-execute lost attempts (check mapreduce.map.maxattempts / reduce.maxattempts).",
        "Inspect host hardware/power and restart the NodeManager once the host is healthy.",
    ],
    "network_disconnection": [
        "Verify connectivity between the task hosts and the ResourceManager / ApplicationMaster (RPC ports, DNS, NIC, switch).",
        "Look for 'Retrying connect to server' and 'Failed to renew lease' events to locate the cut-off host.",
        "Tune ipc.client.connect.max.retries / retry interval so short blips do not kill attempts.",
        "Move running work off the isolated node until the link is stable.",
    ],
}


class LogPulsePredictor:
    def __init__(self, models_dir="models", templates_path="data/raw/templates/Hadoop_templates.csv"):
        import joblib
        import torch

        md = Path(models_dir)
        self.templates = load_templates(templates_path)
        self.error_ids = error_event_ids(self.templates)

        self.pred_cfg = load_json(md / "prediction_config.json")
        self.feature_cols = self.pred_cfg["feature_cols"]
        self.job_det_cols = self.pred_cfg["job_detector_cols"]
        self.job_type_cols = self.pred_cfg["job_type_cols"]
        self.t_job = self.pred_cfg["job_threshold"]
        self.types = self.pred_cfg["failure_types"]
        self.t_medium = self.pred_cfg["risk_thresholds"]["medium"]
        self.t_high = self.pred_cfg["risk_thresholds"]["high"]

        an = load_json(md / "anomaly_thresholds.json")
        self.anomaly_thr = an["thresholds"]
        self.dl_cfg = load_json(md / "deeplog_config.json")
        self.n_events = int(self.dl_cfg["n_events"])

        self.novelty = NoveltyDetector.from_json(load_json(md / "novelty.json"))
        self.pca = joblib.load(md / "pca.joblib")
        self.iforest = joblib.load(md / "iforest.joblib")
        self.deeplog = build_deeplog(self.n_events, self.dl_cfg["emb"], self.dl_cfg["hidden"], self.dl_cfg["layers"])
        self.deeplog.load_state_dict(torch.load(md / "deeplog.pt", map_location="cpu"))
        self.deeplog.eval()

        self.m_failure = joblib.load(md / "lgbm_failure.joblib")
        self.m_early = joblib.load(md / "lgbm_early_warning.joblib")
        self.m_type = joblib.load(md / "lgbm_failure_type.joblib")
        self.m_job = joblib.load(md / "job_failure_detector.joblib")
        self.m_job_type = joblib.load(md / "job_failure_type.joblib")

    # ------------------------------------------------------------------ helpers
    def _validate(self, events):
        if not isinstance(events, (list, tuple, np.ndarray)) or len(events) == 0:
            raise ValueError("events must be a non-empty list of integer event IDs")
        if len(events) > MAX_EVENTS:
            raise ValueError(f"sequence too long ({len(events)} > {MAX_EVENTS})")
        s = [int(e) for e in events]
        bad = [e for e in s if not 1 <= e <= self.n_events]
        if bad:
            raise ValueError(f"event IDs must be in 1..{self.n_events}; got e.g. {bad[:5]}")
        return s

    @staticmethod
    def _is_am(container_id: str) -> bool:
        return str(container_id).endswith("_000001")

    def _features(self, s, is_am):
        f = seq_features(s, self.n_events, self.error_ids)
        f["is_am"] = int(is_am)
        return pd.DataFrame([f])[self.feature_cols].astype(float)

    def _band(self, p):
        return "High" if p >= self.t_high else "Medium" if p >= self.t_medium else "Low"

    def _tpl(self, f):
        return self.templates[int(f[1:]) - 1] if f.startswith("E") and f[1:].isdigit() else f

    def _anomaly(self, s, x):
        logx = np.log1p(x[self.pca["feature_cols"]].to_numpy())
        z = self.pca["scaler"].transform(logx)
        spe = float(((z - self.pca["pca"].inverse_transform(self.pca["pca"].transform(z))) ** 2).sum())
        ifs = float(-self.iforest["model"].score_samples(np.log1p(x[self.iforest["feature_cols"]].to_numpy()))[0])
        n_miss, miss_pos, topg = deeplog_predict(self.deeplog, s, self.dl_cfg["h"], self.dl_cfg["g"])
        scores = {"M0_novelty": self.novelty.score(s), "M1_pca": spe, "M2_iforest": ifs, "M3_deeplog": float(n_miss)}
        flags = {k: bool(v > self.anomaly_thr[k]) for k, v in scores.items()}
        dl_ev = [{"position": int(p), "event_id": int(s[p]), "template": self.templates[s[p] - 1],
                  "expected_event_ids": [int(e) for e in topg[p] if e > 0][:3],
                  "reason": "unexpected at this point of the sequence (DeepLog)"} for p in miss_pos[:5]]
        return scores, flags, dl_ev

    def _explain(self, x, top=5):
        contrib = self.m_failure.predict(x, pred_contrib=True)[0][:-1]
        out = []
        for i in np.argsort(-contrib)[:top]:
            if contrib[i] <= 0:
                break
            f = self.feature_cols[i]
            out.append({"feature": f, "value": float(x.iloc[0, i]), "contribution": round(float(contrib[i]), 3),
                        "meaning": self._tpl(f)})
        return out

    # ------------------------------------------------------------------ public API
    def analyze_container(self, container_id, events, partial=False):
        """partial=True → the log is still growing: use the early-warning model."""
        s = self._validate(events)
        x = self._features(s, self._is_am(container_id))
        scores, flags, dl_ev = self._anomaly(s, x)
        votes = int(sum(flags.values()))
        model = self.m_early if partial else self.m_failure
        p = float(model.predict_proba(x)[0, 1])
        risk = self._band(p)
        notes = []
        if risk == "Low" and votes >= 2:
            risk = "Medium"
            notes.append(f"{votes}/4 anomaly detectors flagged this container although the failure model is unsure")
        tp = dict(zip(self.types, (float(v) for v in self.m_type.predict_proba(x)[0])))
        ftype = max(tp, key=tp.get) if risk != "Low" else None
        # only report evidence from detectors that actually fired
        evidence = (self.novelty.evidence(s, self.templates, top=5) if flags["M0_novelty"] else []) + \
                   (dl_ev if flags["M3_deeplog"] else [])
        return {
            "container_id": container_id, "n_events": len(s), "partial_log": bool(partial),
            "anomaly_scores": {k: round(v, 4) for k, v in scores.items()},
            "anomaly_flags": flags, "anomaly_votes": votes, "is_anomaly": votes >= 2,
            "p_failure": round(p, 4), "risk_level": risk,
            "failure_type": ftype, "failure_type_proba": {k: round(v, 4) for k, v in tp.items()},
            "evidence": evidence[:8], "top_features": self._explain(x),
            "recommendations": RECOMMENDATIONS.get(ftype, []) if ftype else [],
            "notes": notes,
        }

    def analyze_job(self, app_id, containers: dict, partial=False):
        """containers: {container_id: [event ids]} for one job (application)."""
        if not containers:
            raise ValueError("containers must be a non-empty dict")
        results = [self.analyze_container(cid, ev, partial) for cid, ev in containers.items()]

        sums = np.zeros(self.n_events)
        present = np.zeros(self.n_events)
        for cid, ev in containers.items():
            c = np.bincount(np.asarray(self._validate(ev)), minlength=self.n_events + 1)[1:]
            sums += c
            present += c > 0
        jf = {f"E{i + 1}": np.log1p(v) for i, v in enumerate(sums)}
        jf.update({f"P{i + 1}": v / len(containers) for i, v in enumerate(present)})
        jf["n_containers"] = np.log1p(len(containers))
        jf["n_am_containers"] = sum(self._is_am(c) for c in containers)
        jrow = pd.DataFrame([jf])
        p_job = float(self.m_job.predict_proba(jrow[self.job_det_cols])[0, 1])
        type_proba = np.zeros(len(self.types))
        type_proba[self.m_job_type.classes_] = self.m_job_type.predict_proba(jrow[self.job_type_cols].to_numpy())[0]
        tp = {t: round(float(v), 4) for t, v in zip(self.types, type_proba)}

        n_high = sum(r["risk_level"] == "High" for r in results)
        n_med = sum(r["risk_level"] == "Medium" for r in results)
        if n_high >= 1 and p_job >= self.t_job:
            risk = "High"
        elif n_high >= 1 or p_job >= self.t_job:
            risk = "Medium"
        else:
            risk = "Low"
        ftype = max(tp, key=tp.get) if risk != "Low" else None
        top = sorted(results, key=lambda r: -r["p_failure"])[:3]
        return {
            "app_id": app_id, "n_containers": len(results), "partial_log": bool(partial),
            "job_p_failure": round(p_job, 4), "job_risk": risk,
            "n_high_risk_containers": n_high, "n_medium_risk_containers": n_med,
            "failure_type": ftype, "failure_type_proba": tp,
            "top_containers": [{"container_id": r["container_id"], "p_failure": r["p_failure"],
                                "risk_level": r["risk_level"], "evidence": r["evidence"][:3],
                                "top_features": r["top_features"][:3]} for r in top],
            "recommendations": RECOMMENDATIONS.get(ftype, []) if ftype else [],
            "containers": results,
        }


def summarize_for_llm(job_result: dict, max_evidence: int = 6) -> str:
    """Compact, factual text for the Advisor agent's prompt (no raw log lines, template text only)."""
    r = job_result
    lines = [f"Job {r['app_id']}: risk={r['job_risk']}, model failure probability={r['job_p_failure']:.2f}, "
             f"{r['n_high_risk_containers']} high-risk and {r['n_medium_risk_containers']} medium-risk containers "
             f"out of {r['n_containers']}."]
    if r["failure_type"]:
        probs = ", ".join(f"{k}={v:.2f}" for k, v in sorted(r["failure_type_proba"].items(), key=lambda kv: -kv[1]))
        lines.append(f"Most likely failure type: {r['failure_type']} ({probs}).")
    seen, ev_lines = set(), []
    for c in [c for c in r["top_containers"] if c["risk_level"] != "Low"]:
        for e in c["evidence"]:
            key = e["event_id"]
            if key in seen:
                continue
            seen.add(key)
            ev_lines.append(f"- {c['container_id'].split('/')[-1]}: E{e['event_id']} \"{(e.get('template') or '').strip()[:140]}\" "
                            f"({e['reason']}{', x' + str(e['count']) if 'count' in e else ''})")
    if not ev_lines:   # no detector fired: fall back to the failure model's main reasons
        for c in [c for c in r["top_containers"] if c["risk_level"] != "Low"][:2]:
            for f in c.get("top_features", [])[:2]:
                ev_lines.append(f"- {c['container_id'].split('/')[-1]}: {f['feature']}={f['value']:.3g} "
                                f"\"{str(f['meaning']).strip()[:120]}\" (pushes failure probability up)")
    if not ev_lines and r["job_risk"] == "Low":
        lines.append("No container shows significant anomalies; behaviour matches normal runs.")
    if ev_lines:
        lines.append("Evidence:")
        lines += ev_lines[:max_evidence]
    if r["recommendations"]:
        lines.append("Suggested actions (runbook):")
        lines += [f"- {a}" for a in r["recommendations"]]
    return "\n".join(lines)
