"""Agent 0: ingestion -> [anomaly || metrics] -> findings. Day 2 adds the remaining agents."""

import asyncio
import time
from collections.abc import Callable
from datetime import UTC, datetime
from functools import lru_cache

from langgraph.graph import END, START, StateGraph

from app.agents.anomaly import RANK, detect_anomalies, load_baseline
from app.agents.findings import summarise, timeline
from app.agents.ingestion import ingest, write_parquet
from app.agents.metrics import compute_metrics
from app.config import contract, get_settings
from app.state import PipelineState
from app.utils.templates import load_templates
from contracts.schemas import (
    AgentReport,
    Compression,
    ResultPayload,
    RunRequest,
    RunSummary,
    Scenario,
    StatusEvent,
    Timings,
)

Emit = Callable[[StatusEvent], None]


@lru_cache
def scenarios() -> dict[str, Scenario]:
    return {s["id"]: Scenario(**s) for s in contract("scenarios.json")}


def _node(name: str, work, emit: Emit):
    """Run CPU-bound `work(state) -> (update, decision, evidence)` off the event loop."""

    async def run(state: PipelineState) -> dict:
        def status(value: str, duration: float | None, message: str) -> None:
            emit(StatusEvent(
                run_id=state["run_id"], agent=name, state=value, duration_ms=duration,
                message=message, timestamp=datetime.now(UTC),
            ))

        status("running", None, "")
        started = time.perf_counter()
        try:
            update, decision, evidence = await asyncio.get_running_loop().run_in_executor(
                None, work, state
            )
        except Exception:
            status("failed", None, f"{name} failed")
            raise
        duration = round((time.perf_counter() - started) * 1000, 1)
        status("done", duration, decision)
        report = AgentReport(
            agent=name, status="done", decision=decision, evidence_ids=evidence,
            duration_ms=duration,
        )
        return {**update, "reports": [report]}

    return run


def _ingestion(state: PipelineState):
    settings, request = get_settings(), state["request"]
    scenario = scenarios()[request.scenario_id]
    templates = load_templates(settings.artifacts_dir / "drain3_state.bin")
    parsed = ingest(settings.data_dir / scenario.application_id, templates, request.as_of)
    suffix = f"{request.as_of:%Y%m%dT%H%M%S}" if request.as_of else "full"
    write_parquet(parsed, settings.processed_dir / f"{parsed.app_id}_{suffix}.parquet")
    significant = sum(e.is_significant for e in parsed.events)
    decision = (
        f"{len(parsed.events)} events from {parsed.containers} containers, {significant} key events"
    )
    now = request.as_of or parsed.events[-1].timestamp
    return {"parsed": parsed, "now": now}, decision, []


def _anomaly(state: PipelineState):
    baseline = load_baseline(get_settings().artifacts_dir / "baseline.json")
    result = detect_anomalies(state["parsed"], state["now"], baseline)
    decision = f"{len(result.anomalies)} anomalies in {len(result.incidents)} incident(s)"
    if baseline.version == "stub":
        decision += " (no baseline: run ml.build_baseline)"
    evidence = [i for a in result.anomalies[:3] for i in a.event_ids[:2]]
    return {"anomalies": result}, decision, evidence


def _metrics(state: PipelineState):
    series = compute_metrics(state["parsed"])
    available = sum(s.source != "unavailable" for s in series)
    return {"metrics": series}, f"{available} series computed; CPU and memory not logged", []


def _findings(state: PipelineState):
    parsed, found, request = state["parsed"], state["anomalies"], state["request"]
    scenario = scenarios()[request.scenario_id]
    risk = max((a.severity for a in found.anomalies), key=RANK.__getitem__, default="Low")
    if found.incidents:
        headline = max(found.incidents, key=lambda i: RANK[i.risk]).title
    else:
        headline = "No incident detected"
    significant = sum(e.is_significant for e in parsed.events)
    result = ResultPayload(
        summary=RunSummary(
            run_id=state["run_id"], scenario_id=request.scenario_id,
            application_id=parsed.app_id, execution_mode=request.execution_mode,
            as_of=request.as_of, highest_risk=risk, headline=headline,
        ),
        profile=parsed.profile(scenario.job_type),
        findings=summarise(parsed, found),
        compression=Compression(
            raw_lines=parsed.lines, significant_events=significant,
            incidents=len(found.incidents), actions=0,
        ),
        timings=Timings(per_agent={}),
        metrics_series=state["metrics"],
        timeline=timeline(parsed),
        anomalies=found.anomalies,
        incidents=found.incidents,
        agent_trace=[],
    )
    return {"result": result}, f"Highest risk {risk}", []


def build_graph(mode: str, emit: Emit):
    graph = StateGraph(PipelineState)
    for name, work in [
        ("ingestion", _ingestion), ("anomaly", _anomaly),
        ("metrics", _metrics), ("findings", _findings),
    ]:
        graph.add_node(f"{name}_agent", _node(name, work, emit))
    graph.add_edge(START, "ingestion_agent")
    if mode == "parallel":
        graph.add_edge("ingestion_agent", "anomaly_agent")
        graph.add_edge("ingestion_agent", "metrics_agent")
        graph.add_edge(["anomaly_agent", "metrics_agent"], "findings_agent")
    else:
        graph.add_edge("ingestion_agent", "anomaly_agent")
        graph.add_edge("anomaly_agent", "metrics_agent")
        graph.add_edge("metrics_agent", "findings_agent")
    graph.add_edge("findings_agent", END)
    return graph.compile()


async def run_pipeline(
    run_id: str, request: RunRequest, emit: Emit = lambda _: None
) -> ResultPayload:
    started = time.perf_counter()
    state = await build_graph(request.execution_mode, emit).ainvoke(
        {"run_id": run_id, "request": request, "reports": []}
    )
    wall = round((time.perf_counter() - started) * 1000, 1)
    result: ResultPayload = state["result"]
    result.agent_trace = state["reports"]
    result.timings = Timings(
        per_agent={r.agent: r.duration_ms for r in state["reports"]},
        parallel_ms=wall if request.execution_mode == "parallel" else None,
        sequential_ms=wall if request.execution_mode == "sequential" else None,
    )
    return result
