"""Turn one analysis (the agents' ResultPayload + Agent 1's event table) into retrievable documents.

Two kinds of material:
* **Agent outputs** -> short passages (summary, root cause, each prediction, recommendation, anomaly window,
  timeline entry, evidence-graph node, trained-model findings, node/service health). Each keeps the event_ids
  it rests on, so retrieving a passage also retrieves the log lines that support it.
* **Log lines** -> every parsed event goes into a full-text index; each distinct template also becomes a
  passage ("seen 812 times on 3 nodes, first at ..."), which gives the semantic search something compact.

The scenario picked in the UI is the true label, so `scenario_id` is never written into any document.
"""
from __future__ import annotations

import pandas as pd

from app.rag.store import Document, LogRow

WEIGHTS = {"summary": 1.3, "root_cause": 1.3, "prediction": 1.2, "recommendation": 1.1, "model": 1.1,
           "anomaly": 1.0, "graph": 1.0, "timeline": 1.0, "template": 0.9, "health": 0.8, "classifier": 0.8}
MAX_TEMPLATE_EXAMPLES = 5


def text(value) -> str:
    """Parquet turns missing strings into NaN/None; treat both as empty."""
    return value if isinstance(value, str) else ""


def human(value) -> str:
    return (text(value) or "none").replace("_", " ")


def clock(stamp: str | None) -> str:
    return stamp[11:19] if stamp and len(stamp) >= 19 else (stamp or "")


def doc(kind: str, ref: str, title: str, body: str, event_ids=(), timestamp: str | None = None) -> Document:
    return Document(kind, ref, title, " ".join(body.split()), list(dict.fromkeys(event_ids)), timestamp,
                    WEIGHTS[kind])


def agent_documents(result: dict) -> list[Document]:
    docs: list[Document] = []
    summary, root = result["summary"], result["root_cause"]

    docs.append(doc(
        "summary", "summary", f"Run summary for {result['application_id']}",
        f"Health {summary['health']}. {result['advisor_summary']['text']} "
        f"{summary['total_events']} log events, {summary['error_count']} errors, {summary['warn_count']} warnings, "
        f"{summary['anomaly_count']} anomalies across {summary['containers']} containers on nodes "
        f"{', '.join(summary['nodes'])}. Highest-risk node {summary['highest_risk_node'] or 'none'}, highest-risk "
        f"service {summary['highest_risk_service'] or 'none'}. Predicted failure type "
        f"{human(summary['predicted_failure_type'])}. Log period {summary['time_start']} to {summary['time_end']}.",
        root["evidence"][:4]))

    docs.append(doc(
        "root_cause", "root_cause", f"Root cause: {human(root['failure_type'])}",
        f"Likely root cause {human(root['failure_type'])} (signature confidence {root['confidence']:.2f}) on suspect "
        f"node {root['suspect_node'] or 'unknown'}. {root['explanation']}", root["evidence"]))

    for p in result["predictions"]:
        ttf = (f"time to failure about {p['ttf_seconds']:.0f} s ({human(p['ttf_status'])})"
               if p["ttf_seconds"] is not None else f"no time to failure ({human(p['ttf_status'])})")
        warning = (f"First warning at {clock(p['first_warning_at'])} from {human(p['warning_source'])}"
                   + (f", {p['lead_seconds']:.0f} s before the failure onset" if p["lead_seconds"] else "") + "."
                   if p["first_warning_at"] else "No early warning.")
        docs.append(doc(
            "prediction", p["id"], f"{p['risk_level']} risk: {p['target_type']} {p['target']}",
            f"{p['risk_level']} risk of {human(p['failure_type'])} on {p['target_type']} {p['target']}, "
            f"{p['score_kind']} score {p['risk_score']:.2f}; {ttf}. {warning} Failure onset "
            f"{clock(p['onset_at']) or 'not seen'}.",
            [*p["warning_evidence"], *p["evidence"]], p["first_warning_at"] or p["onset_at"]))

    for r in result["recommendations"]:
        docs.append(doc(
            "recommendation", r["id"], f"Action {r['rank']}: {r['title']}",
            f"Recommended action {r['rank']}: {r['title']}. {r['action']} Why: {r['why']} Expected impact: "
            f"{r['expected_impact']}. Estimated recovery {r['est_recovery']}. Confidence {r['confidence']:.2f}.",
            r["evidence"]))

    for a in result["anomalies"]:
        state = "anomaly" if a["is_anomaly"] else "spike judged normal"
        docs.append(doc(
            "anomaly", a["id"], f"{a['severity']} {human(a['kind'])} on {a['node']}",
            f"{a['severity']} severity {human(a['kind'])} ({state}) in container {a['container_id']} on node "
            f"{a['node']} from {clock(a['window_start'])} to {clock(a['window_end'])}, score {a['score']:.2f}, "
            f"detected by {', '.join(a['detectors'])}.", a["evidence"], a["window_start"]))

    for t in result["timeline"]:
        docs.append(doc(
            "timeline", t["event_id"], f"{clock(t['timestamp'])} {human(t['signal'])} on {t['node']}",
            f"At {t['timestamp']} {human(t['signal'])} on node {t['node']} ({t['service']}), {t['count']} times: "
            f"{t['message']}", [t["event_id"]], t["timestamp"]))

    graph = result["evidence_graph"]
    labels = {n["id"]: n["label"] for n in graph["nodes"]}
    for n in graph["nodes"]:
        causes = [labels.get(e["source"], e["source"]) for e in graph["edges"] if e["target"] == n["id"]]
        effects = [labels.get(e["target"], e["target"]) for e in graph["edges"] if e["source"] == n["id"]]
        root_mark = " This is the root-cause node of the evidence graph." if n["id"] == graph["root_cause_node"] else ""
        docs.append(doc(
            "graph", n["id"], f"Evidence: {n['label']}",
            f"{n['severity']} {n['type']} '{n['label']}' ({human(n['signal'])}) on node {n['node']}, service "
            f"{n['service']}, {n['count']} events, first seen {n['first_seen']}.{root_mark} "
            f"Preceded by: {', '.join(causes[:5]) or 'nothing'}. Leads to: {', '.join(effects[:5]) or 'nothing'}.",
            n["event_ids"][:6], n["first_seen"]))

    classifier = result["classifier"]
    if classifier["status"] == "ok":
        probs = ", ".join(f"{human(k)} {v:.2f}" for k, v in sorted(classifier["probabilities"].items(),
                                                                   key=lambda kv: -kv[1]))
        docs.append(doc("classifier", "classifier", "Classifier verdict",
                        f"The trained classifier predicts {human(classifier['predicted_label'])}. Probabilities: "
                        f"{probs}. Container votes: "
                        f"{', '.join(f'{human(k)} {v}' for k, v in classifier['container_votes'].items())}."))

    analysis = result.get("model_analysis")
    if analysis:
        job = analysis["job"]
        docs.append(doc("model", "job", "Trained models: job verdict",
                        f"The job model gives failure probability {job['failure_probability']:.2f} ({job['risk_level']} "
                        f"risk), failure type {human(job['failure_type'])}. DeepLog flagged "
                        f"{analysis['deeplog']['containers_flagged']} of {analysis['deeplog']['containers']} containers."))
        for c in analysis["containers"][:10]:
            surprises = "; ".join(u["template"] for u in c["unexpected"][:3])
            novel = "; ".join(f"{n['template']} x{n['count']}" for n in c["never_seen_in_normal"][:3])
            reasons = "; ".join(r["meaning"] for r in c["reasons"][:3])
            ids = [u["event_id"] for u in c["unexpected"]] + [n["event_id"] for n in c["never_seen_in_normal"]]
            ids += [r["event_id"] for r in c["reasons"] if r["event_id"]]
            docs.append(doc(
                "model", c["container_id"], f"Trained models: container {c['container_id']}",
                f"Container {c['container_id']} on node {c['node']}: {c['risk_level']} risk, failure probability "
                f"{c['failure_probability']:.2f}, {c['deeplog_unexpected']} events unexpected for DeepLog. "
                f"Unexpected: {surprises or 'none'}. Never seen in normal runs: {novel or 'none'}. "
                f"Model reasons: {reasons or 'none'}.", ids, c["early_warning_at"]))

    for kind_name, rows in (("node", result["metrics_series"]["node_health"]),
                            ("service", result["metrics_series"]["service_health"])):
        for h in rows:
            docs.append(doc("health", f"{kind_name}:{h['name']}", f"{kind_name.title()} health: {h['name']}",
                            f"{kind_name.title()} {h['name']}: {h['events']} events, {h['errors']} errors, "
                            f"{h['warns']} warnings, {h['risk_level']} risk."))
    return docs


def incident_signals(result: dict) -> list[str]:
    """What the agents found, as comparable labels: signals in the evidence graph and timeline, anomaly kinds."""
    signals = {f"signal:{n['signal']}" for n in result["evidence_graph"]["nodes"]}
    signals |= {f"signal:{t['signal']}" for t in result["timeline"]}
    signals |= {f"anomaly:{a['kind']}" for a in result["anomalies"] if a["is_anomaly"]}
    return sorted(signals)


def template_documents(events: pd.DataFrame) -> list[Document]:
    """One passage per log template, with the most telling example lines as its evidence."""
    docs = []
    ranked = events.assign(problem=(events["is_warn"] | events["is_error"]).astype(int))
    for template_id, group in ranked.groupby("template_id", sort=False):
        first = group.iloc[0]
        levels = ", ".join(f"{level} {n}" for level, n in group["level"].value_counts().items())
        nodes = sorted(group["host_node"].unique().tolist())
        examples = group.sort_values(["problem", "ts"], ascending=[False, True]).head(MAX_TEMPLATE_EXAMPLES)
        trace = f" Exception: {text(first['exception_type'])}." if text(first["exception_type"]) else ""
        docs.append(doc(
            "template", str(template_id), f"Log pattern: {str(first['template_text'])[:120]}",
            f"Log message pattern '{first['template_text']}' from {first['component']} ({first['service']}), seen "
            f"{len(group)} times ({levels}) on {', '.join(nodes[:6])} between {group['ts'].min():%H:%M:%S} and "
            f"{group['ts'].max():%H:%M:%S}, signal {human(first['signal'])}.{trace} Example: {text(first['raw_message'])[:300]}",
            examples["event_id"].tolist(), group["ts"].min().isoformat(timespec="milliseconds")))
    return docs


def log_rows(events: pd.DataFrame) -> list[LogRow]:
    rows = []
    for r in events.itertuples():
        body = (f"{r.level} {r.component} {r.service} {r.host_node} {r.container_id} {human(r.signal)} "
                f"{text(r.raw_message)} {text(r.exception_type)} {text(r.trace)[:400]}")
        rows.append(LogRow(r.event_id, r.ts.isoformat(timespec="milliseconds"), r.level, r.host_node,
                           r.container_id, int(r.template_id), body))
    return rows
