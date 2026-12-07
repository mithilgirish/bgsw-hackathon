"""Agent 3 - Correlation & Enrichment: timeline, cause->effect evidence graph, root cause."""
from __future__ import annotations

import json
from pathlib import Path

import networkx as nx
import pandas as pd

from app.utils.metrics import stamp
from app.utils.progress import report
from app.utils.signals import CAUSES, WEIGHTS, rank_causes

LINK_SECONDS = 180  # an effect must start within this long of its cause
MAX_NODES = 25
TOPOLOGY = Path(__file__).resolve().parents[2] / "contracts" / "service_topology.json"
DEPENDS_ON: dict[str, list[str]] = json.loads(TOPOLOGY.read_text(encoding="utf-8"))["depends_on"]


def group_problems(events: pd.DataFrame) -> list[dict]:
    """One graph node per (what happened, on which machine)."""
    problem = events[events["signal"].notna() | events["is_error"] | events["is_warn"]]
    if problem.empty:
        return []
    kind = problem["signal"].fillna("other_" + problem["level"].str.lower())
    groups = []
    for (signal, node), rows in problem.groupby([kind, problem["host_node"]], sort=False):
        weight = WEIGHTS.get(signal, 2 if signal == "other_error" else 1)
        first = rows.iloc[0]
        groups.append({
            "id": f"{signal}@{node}", "signal": signal, "node": node, "weight": weight, "count": len(rows),
            "service": first["service"], "first": first["ts"], "event_ids": rows["event_id"].head(6).tolist(),
            "containers": set(rows["container_id"]), "message": first["raw_message"],
            "text": " ".join(rows["raw_message"].head(40)).upper(),
        })
    groups.sort(key=lambda g: (-g["weight"], -g["count"]))
    return sorted(groups[:MAX_NODES], key=lambda g: g["first"])


def build_graph(groups: list[dict]) -> nx.DiGraph:
    """Edge cause -> effect only when the cause started first, soon enough, AND they are related."""
    graph = nx.DiGraph()
    for group in groups:
        graph.add_node(group["id"])
    for i, cause in enumerate(groups):
        for effect in groups[i + 1:]:
            gap = (effect["first"] - cause["first"]).total_seconds()
            if gap > LINK_SECONDS:
                continue
            if cause["containers"] & effect["containers"]:
                relation, strength = "same_container", 1.0
            elif cause["node"] != "unknown" and cause["node"] in effect["text"] and cause["node"] != effect["node"]:
                relation, strength = "references_node", 0.9
            elif cause["node"] == effect["node"] and cause["node"] != "unknown":
                relation, strength = "same_node", 0.7
            elif cause["signal"] == effect["signal"]:
                relation, strength = "follows", 0.4
            else:
                continue
            graph.add_edge(cause["id"], effect["id"], relation=relation, weight=round(strength / (1 + gap / 60), 3),
                           dependency=cause["service"] in DEPENDS_ON.get(effect["service"], []))
    return graph


def pick_root(groups: list[dict], graph: nx.DiGraph) -> dict | None:
    """Centrality (how much follows from it) + earliest onset + severity."""
    if not groups:
        return None
    centrality = nx.pagerank(graph.reverse(), weight="weight") if graph.number_of_edges() else {}
    top = max(centrality.values(), default=1) or 1
    first = groups[0]["first"]
    span = max((groups[-1]["first"] - first).total_seconds(), 1)
    serious = [g for g in groups if g["weight"] == 3] or groups

    def score(group: dict) -> float:
        earliness = 1 - (group["first"] - first).total_seconds() / span
        return 0.35 * centrality.get(group["id"], 0) / top + 0.35 * earliness + 0.3 * group["weight"] / 3

    return max(serious, key=score)


# failure type -> signal logged by the troubled machine itself (a cut-off host logs "unreachable")
LOCAL_FAULTS = {"disk_full": "disk_full", "memory_exhaustion": "memory_pressure",
                "network_disconnection": "host_unreachable"}


def suspect_node(events: pd.DataFrame, root: dict, failure_type: str) -> tuple[str | None, str]:
    """(machine to look at, why it was picked)."""
    nodes = [n for n in events["host_node"].unique() if n != "unknown"]
    failing = events[events["signal"].notna()]
    if failure_type in LOCAL_FAULTS:
        signal = LOCAL_FAULTS[failure_type]
        own = failing[(failing["signal"] == signal) & failing["host_node"].isin(nodes)]
        if len(own):
            return str(own["host_node"].mode()[0]), f"it logged the most '{signal.replace('_', ' ')}' errors"
    messages = failing["raw_message"]
    lost = messages.str.extract(r"unusable node ([\w-]+)", expand=False).dropna()
    if len(lost):
        return str(lost.str.upper().mode()[0]), "the logs report it as an unusable node"
    # Every machine talks to the NameNode (:9000) and ResourceManager (:8030), so those mentions say nothing.
    peers = messages.str.replace(r"[\w.-]+(?:/[\d.]+)?:(?:9000|8030)\b", " ", regex=True).str.upper()
    mentions = {n: int((peers.str.contains(n, regex=False) & (failing["host_node"] != n)).sum()) for n in nodes}
    if mentions and max(mentions.values()) > 0:
        return max(mentions, key=mentions.get), ("failing lines on other machines mention it most; it may be the "
                                                 "unreachable peer rather than the cause")
    return (root["node"] if root["node"] != "unknown" else None), "the first serious event happened there"


def run(events: pd.DataFrame) -> dict:
    report("Grouping problem events")
    groups = group_problems(events)
    report("Linking event groups", facts={"Event groups": len(groups)})
    graph = build_graph(groups)
    report("Ranking likely causes", facts={"Links": graph.number_of_edges()})
    root = pick_root(groups, graph)
    counts = events["signal"].value_counts().to_dict()
    ranking = rank_causes(counts)

    nodes = [{
        "id": g["id"], "label": f"{g['signal'].replace('_', ' ')} on {g['node']}",
        "type": "fault" if g["signal"] in WEIGHTS else "problem", "signal": g["signal"], "node": g["node"],
        "service": g["service"], "severity": {3: "High", 2: "Medium", 1: "Low"}[g["weight"]],
        "count": g["count"], "first_seen": stamp(g["first"]), "event_ids": g["event_ids"],
    } for g in groups]
    edges = [{"source": a, "target": b, "relation": d["relation"], "weight": d["weight"], "dependency": d["dependency"]}
             for a, b, d in graph.edges(data=True)]
    timeline = [{"timestamp": stamp(g["first"]), "node": g["node"], "service": g["service"], "signal": g["signal"],
                 "count": g["count"], "event_id": g["event_ids"][0], "message": g["message"][:300]} for g in groups]

    # Name a failure type only when at least one High-severity signature exists; weaker hints are not enough.
    if ranking and not any(WEIGHTS[s] == 3 for s in counts):
        failure_type, confidence = "unclassified", 0.0
        evidence = [e for g in groups if g["weight"] >= 2 for e in g["event_ids"][:2]][:6]
    elif ranking:
        failure_type, confidence = ranking[0]
        support = [g for g in groups if g["signal"] in CAUSES[failure_type]]
        evidence = [e for g in sorted(support, key=lambda g: -g["weight"]) for e in g["event_ids"][:2]][:6]
    else:
        failure_type, confidence, evidence = "none", 0.0, []

    if root is None or failure_type in ("none", "unclassified"):
        explanation = ("No known fault signature was found in this run." if failure_type == "none" else
                       "Some warnings were found, but nothing serious enough to name a failure type.")
        node, root_id = None, None if root is None else root["id"]
    else:
        (node, reason), root_id = suspect_node(events, root, failure_type), root["id"]
        explanation = (f"Earliest well-connected serious event: {root['signal'].replace('_', ' ')} on {root['node']} "
                       f"at {stamp(root['first'])}. Signature mix points to {failure_type.replace('_', ' ')}. "
                       "Order and shared containers/nodes suggest, but do not prove, causation.")
        if node:  # the recommended actions name this machine, so say why
            explanation += f" Suspect node is {node}, because {reason}."
    return {
        "graph": {"nodes": nodes, "edges": edges, "root_cause_node": root_id},
        "timeline": timeline,
        "root_cause": {"failure_type": failure_type, "confidence": confidence, "suspect_node": node,
                       "graph_node_id": root_id, "explanation": explanation, "evidence": evidence},
        "signal_counts": {str(k): int(v) for k, v in counts.items()},
    }
