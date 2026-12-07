"""Agent 0 - Orchestrator: LangGraph fan-out/fan-in, timeouts, retries, fallbacks, timings and caching.

    ingestion -> [ anomaly | correlation | metrics ] -> prediction -> advisor
"""
from __future__ import annotations

import asyncio
import multiprocessing
import time
import uuid
from collections.abc import Awaitable, Callable
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from langgraph.graph import END, START, StateGraph

from app.agents import advisor, anomaly, correlation, ingestion, prediction
from app.config import Settings
from app.llm import client
from app.ml import loader, suite
from app.state import PipelineState
from app.utils import cache, metrics, progress, scenarios
from contracts.schemas import ResultPayload

PIPELINE_VERSION = "10"  # bump when agent logic changes, so old cached results are ignored
AGENTS = ["ingestion", "anomaly", "correlation", "metrics", "prediction", "advisor"]
PARALLEL = ["anomaly", "correlation", "metrics"]
Emit = Callable[[dict], None]


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


_pool: ProcessPoolExecutor | None = None
_progress_queue = None


def process_pool() -> ProcessPoolExecutor:
    """One long-lived pool: threads cannot run these CPU-bound agents at the same time."""
    global _pool, _progress_queue
    if _pool is None:
        # "spawn" on every OS: forking a process that already runs threads can deadlock.
        context = multiprocessing.get_context("spawn")
        _progress_queue = context.Queue()
        progress.listen(_progress_queue)
        _pool = ProcessPoolExecutor(max_workers=len(PARALLEL), mp_context=context,
                                    initializer=progress.connect, initargs=(_progress_queue,))
    return _pool


def _warm(settings: Settings) -> None:
    """Load the trained models now, so the first analysis does not pay for it."""
    try:
        if suite.status(settings.models_dir) == "ready" and suite.templates_file(settings).is_file():
            suite.predictor(settings)
    except Exception:  # the Anomaly agent reports the problem on the first run
        pass
    time.sleep(0.2)  # keeps this worker busy so each submission starts another one


def warm_up(settings: Settings) -> None:
    if settings.agent_executor == "process":
        try:
            for future in [process_pool().submit(_warm, settings) for _ in PARALLEL]:
                future.result()
        except BrokenProcessPool:  # runs fall back to threads, so the API can still start
            shutdown()


def shutdown() -> None:
    global _pool, _progress_queue
    if _pool is not None:
        _pool.shutdown(cancel_futures=True)
        _pool = None
    if _progress_queue is not None:
        _progress_queue.put(None)  # ends the listener thread
        _progress_queue = None


def empty_outputs(settings: Settings) -> dict:
    """What downstream agents receive if an upstream agent fails."""
    return {
        "anomaly": {"windows": [], "anomaly_count": 0, "notes": [], "model": None, "silent": [], "classifier": {
            "status": "error", "model_file": None, "predicted_label": None, "probabilities": {},
            "container_votes": {}, "note": "Anomaly agent failed."}},
        "correlation": {"graph": {"nodes": [], "edges": [], "root_cause_node": None}, "timeline": [],
                        "signal_counts": {}, "root_cause": {
                            "failure_type": "none", "confidence": 0.0, "suspect_node": None, "graph_node_id": None,
                            "explanation": "Correlation agent failed.", "evidence": []}},
        "metrics": {"window_seconds": settings.window_seconds, "points": [], "top_components": [],
                    "node_health": [], "service_health": []},
        "prediction": {"items": [], "highest_risk_node": None, "highest_risk_service": None,
                       "failure_type": "unknown", "note": "Prediction agent failed."},
    }


def findings(agent: str, update: dict) -> dict[str, int | str]:
    """What a finished agent measured, for the live view. Read from its output, so it cannot differ from it."""
    if agent == "ingestion":
        found = update["ingestion"]
        return {"Log events": found["total_events"], "Containers": found["containers"], "Errors": found["error_count"],
                "Warnings": found["warn_count"], "Templates": found["templates"]}
    if agent == "anomaly":
        found = update["anomalies"]
        values = {"Anomalous windows": found["anomaly_count"], "Silent tasks": len(found["silent"])}
        if model := found.get("model"):
            values["Containers flagged"] = model["deeplog"]["containers_flagged"]
            values["Job failure probability"] = f"{model['job']['failure_probability']:.0%}"
        return values
    if agent == "correlation":
        found = update["correlation"]
        return {"Event groups": len(found["graph"]["nodes"]), "Links": len(found["graph"]["edges"]),
                "Likely cause": found["root_cause"]["failure_type"].replace("_", " ")}
    if agent == "metrics":
        found = update["metrics"]
        return {"Time windows": len(found["points"]), "Machines": len(found["node_health"]),
                "Services": len(found["service_health"])}
    if agent == "prediction":
        items = update["predictions"]["items"]
        values = {"Targets at risk": len(items), "High risk": sum(p["risk_level"] == "High" for p in items)}
        if items:
            values["Top target"] = items[0]["target"]
        return values
    found = update["advice"]
    return {"Actions": len(found["recommendations"]), "Written by": found["provider_used"]}


def build_graph(mode: str, settings: Settings, emit: Emit):
    """Compile a graph for one run. `mode` is "parallel" or "sequential"."""

    def guarded(name: str, key: str, work: Callable[[PipelineState, progress.Sink], Awaitable[dict]], fallback):
        """Per-agent timeout, retry with backoff, graceful fallback, live status and progress."""
        async def node(state: PipelineState) -> dict:
            emit({"agent": name, "state": "running", "at": now()})
            loop, measured, running = asyncio.get_running_loop(), {}, [True]

            def forward(update: dict) -> None:
                if running[0]:  # a late message must not turn a finished agent back into a running one
                    measured.update(update["facts"])
                    emit({"agent": name, "state": "running", "at": now(), "step": update["step"],
                          "done": update["done"], "total": update["total"], "facts": dict(measured)})

            def sink(update: dict) -> None:  # called from worker threads and from the listener thread
                loop.call_soon_threadsafe(forward, update)

            started, failure = time.perf_counter(), ""
            for attempt in range(settings.agent_retries + 1):
                try:
                    update = await asyncio.wait_for(work(state, sink), settings.agent_timeout)
                    duration = round((time.perf_counter() - started) * 1000, 1)
                    running[0] = False
                    emit({"agent": name, "state": "completed", "duration_ms": duration, "at": now(),
                          "facts": {**measured, **findings(name, update)}})
                    return {**update, "timings": [{"agent": name, "duration_ms": duration, "status": "completed"}]}
                except TimeoutError:
                    # The work cannot be cancelled once it is running, so a retry would only run beside it.
                    failure = f"{name}: timed out after {settings.agent_timeout:g} s"
                    break
                except Exception as error:
                    failure = f"{name}: {type(error).__name__}: {error}"[:300]
                    if attempt < settings.agent_retries:
                        await asyncio.sleep(0.2 * 2 ** attempt)
            duration = round((time.perf_counter() - started) * 1000, 1)
            running[0] = False
            emit({"agent": name, "state": "failed", "duration_ms": duration, "message": failure, "at": now()})
            if fallback is None:
                raise RuntimeError(failure)
            return {key: fallback, "errors": [failure],
                    "timings": [{"agent": name, "duration_ms": duration, "status": "failed"}]}
        return node

    async def in_thread(sink, function, *args):
        return await asyncio.get_running_loop().run_in_executor(None, progress.run_here, sink, function, *args)

    async def in_worker(sink, function, *args):
        """For the three parallel agents: a worker process, or a thread if processes are unavailable."""
        if settings.agent_executor != "process":
            return await in_thread(sink, function, *args)
        try:
            pool, token = process_pool(), uuid.uuid4().hex
            with progress.listening(token, sink):
                return await asyncio.get_running_loop().run_in_executor(
                    pool, progress.run_in_worker, token, function, *args)
        except BrokenProcessPool:
            shutdown()
            return await in_thread(sink, function, *args)

    async def ingest(state, sink):
        events, summary = await in_thread(sink, ingestion.run, [Path(f) for f in state.files], Path(state.processed_file))
        return {"events": events, "ingestion": summary}

    async def detect(state, sink):
        return {"anomalies": await in_worker(sink, anomaly.run, state.events, settings)}

    async def correlate(state, sink):
        return {"correlation": await in_worker(sink, correlation.run, state.events)}

    async def measure(state, sink):
        return {"metrics": await in_worker(sink, metrics.compute, state.events, settings.window_seconds)}

    async def predict(state, sink):
        return {"predictions": await in_thread(
            sink, prediction.run, state.events, state.anomalies, state.correlation, settings)}

    async def advise(state, sink):
        with progress.reporting_to(sink):
            return {"advice": await advisor.run(assemble(state), state.events, settings)}

    fallback = empty_outputs(settings)
    graph = StateGraph(PipelineState)
    # Node names are prefixed because LangGraph forbids a node sharing a name with a state key.
    graph.add_node("agent_ingestion", guarded("ingestion", "ingestion", ingest, None))
    graph.add_node("agent_anomaly", guarded("anomaly", "anomalies", detect, fallback["anomaly"]))
    graph.add_node("agent_correlation", guarded("correlation", "correlation", correlate, fallback["correlation"]))
    graph.add_node("agent_metrics", guarded("metrics", "metrics", measure, fallback["metrics"]))
    graph.add_node("agent_prediction", guarded("prediction", "predictions", predict, fallback["prediction"]))
    graph.add_node("agent_advisor", guarded("advisor", "advice", advise, {}))

    graph.add_edge(START, "agent_ingestion")
    branches = [f"agent_{name}" for name in PARALLEL]
    if mode == "sequential":
        chain = ["agent_ingestion", *branches, "agent_prediction"]
        for source, target in zip(chain, chain[1:]):
            graph.add_edge(source, target)
    else:
        for branch in branches:
            graph.add_edge("agent_ingestion", branch)
        graph.add_edge(branches, "agent_prediction")  # join barrier
    graph.add_edge("agent_prediction", "agent_advisor")
    graph.add_edge("agent_advisor", END)
    return graph.compile()


def assemble(state: PipelineState) -> dict:
    """State -> the result shape (without timings, which the caller adds)."""
    summary, found, links, forecast = state.ingestion, state.anomalies, state.correlation, state.predictions
    points = [dict(p) for p in state.metrics["points"]]
    spans = [(a["window_start"], a["window_end"]) for a in found["windows"] if a["is_anomaly"]]
    for point in points:
        point["anomalous"] = any(begin <= point["timestamp"] < end for begin, end in spans)
    items = forecast["items"]
    failed = {t["agent"] for t in state.timings if t["status"] == "failed"}
    # Finding nothing only means "healthy" if every step that could have found something actually ran.
    health = ("critical" if any(p["risk_level"] == "High" for p in items)
              else "degraded" if items
              else "unknown" if failed & {"anomaly", "correlation", "prediction"} else "healthy")
    advice = state.advice or {}
    advisor_notes = [f"advisor: {advice['note']}"] if advice.get("note") else []
    result = {
        "scenario_id": state.scenario_id, "application_id": state.application_id,
        "summary": {
            "health": health, "anomaly_count": found["anomaly_count"],
            "highest_risk_service": forecast["highest_risk_service"],
            "highest_risk_node": forecast["highest_risk_node"], "predicted_failure_type": forecast["failure_type"],
            **{k: summary[k] for k in ("total_events", "error_count", "warn_count", "containers", "nodes",
                                       "services", "time_start", "time_end")},
        },
        "metrics_series": {**state.metrics, "points": points},
        "anomalies": found["windows"], "classifier": found["classifier"], "model_analysis": found.get("model"),
        "evidence_graph": links["graph"], "timeline": links["timeline"],
        "root_cause": reconcile(links["root_cause"], forecast),
        "predictions": items, "recommendations": advice.get("recommendations", []),
        "advisor_summary": {"text": advice.get("summary", "Advisor unavailable."),
                            "provider_used": advice.get("provider_used", "template"),
                            "fallback_used": advice.get("fallback_used", True)},
        "errors": [*state.errors, *found.get("notes", []),
                   *([forecast["note"]] if forecast.get("note") else []), *advisor_notes],
    }
    result["evidence_events"] = evidence_events(result, state.events)
    return result


def reconcile(root: dict, forecast: dict) -> dict:
    """Say so when the trained model and the log signatures name different failures."""
    note = advisor.disagreement(root["failure_type"], forecast["failure_type"]) if forecast["items"] else None
    return {**root, "explanation": f"{note} {root['explanation']}"} if note else root


def evidence_events(result: dict, events) -> dict:
    ids: set[str] = set(result["root_cause"]["evidence"])
    for section in ("anomalies", "predictions", "recommendations"):
        for item in result[section]:
            ids.update(item["evidence"])
            ids.update(item.get("warning_evidence", []))
    for container in (result.get("model_analysis") or {}).get("containers", []):
        for section in ("unexpected", "never_seen_in_normal", "reasons"):
            ids.update(item["event_id"] for item in container[section] if item["event_id"])
    for node in result["evidence_graph"]["nodes"]:
        ids.update(node["event_ids"])
    ids.update(entry["event_id"] for entry in result["timeline"])
    return {r.event_id: {
        "event_id": r.event_id, "timestamp": r.ts.isoformat(timespec="milliseconds"), "level": r.level,
        "component": r.component, "node": r.host_node, "container_id": r.container_id,
        "raw_line": r.raw_line[:1000], "stack_trace": r.trace[:3000],
    } for r in events[events["event_id"].isin(ids)].itertuples()}


# ------------------------------------------------------------------ run + cache

def cache_dir(settings: Settings) -> Path:
    return settings.data_dir / "cache"


def input_key(files: list[Path], settings: Settings) -> str:
    models = sorted(f"{p.name}:{p.stat().st_mtime_ns}" for p in settings.models_dir.glob("*") if p.is_file())
    classifier = loader.classifier_path(settings.models_dir)
    llm = f"{settings.llm_mode}|{settings.llm_provider_name}|{settings.llm_base_url}|{settings.llm_model}|{bool(settings.llm_api_key)}|{settings.ollama_model}"
    return cache.input_hash(files, PIPELINE_VERSION, *models, str(classifier), llm,
                            str(settings.window_seconds), str(settings.use_jev))


def record_timing(settings: Settings, key: str, mode: str, wall_ms: float) -> dict:
    path = cache_dir(settings) / "runtimes.json"
    log = cache.read_json(path, {}) or {}
    log.setdefault(key, {})[mode] = wall_ms
    cache.write_json(path, log)
    return log[key]


async def execute(mode: str, state: PipelineState, settings: Settings, emit: Emit) -> tuple[PipelineState, float]:
    started = time.perf_counter()
    final = PipelineState.model_validate(dict(await build_graph(mode, settings, emit).ainvoke(state)))
    wall = round((time.perf_counter() - started) * 1000, 1)
    return final, wall


def agents_only(state: PipelineState, wall: float) -> float:
    """Wall time without the Advisor: its LLM latency varies by seconds and is identical in both modes."""
    advisor_ms = sum(t["duration_ms"] for t in state.timings if t["agent"] == "advisor")
    return round(max(wall - advisor_ms, 0.1), 1)


async def run_pipeline(run_id: str, scenario_id: str, application_id: str | None, mode: str,
                       use_cache: bool, settings: Settings, emit: Emit) -> tuple[dict, bool]:
    """Return (ResultPayload as dict, served_from_cache)."""
    application_id, files = scenarios.files_for(settings.data_dir, scenario_id, application_id)
    key = input_key(files, settings)
    # Results written without a local model are kept apart, so they are not served once Ollama is up.
    names = [p[0] for p in client.providers(settings)]
    ollama_up = "ollama" in names and await client.ollama_available(settings)
    cached_path = cache_dir(settings) / f"input-{scenario_id}-{key}-{mode}{'-ollama' if ollama_up else ''}.json"
    cached = cache.read_json(cached_path) if use_cache else None
    if cached:
        for timing in cached["timings"]["agents"]:
            emit({"agent": timing["agent"], "state": timing["status"], "duration_ms": timing["duration_ms"],
                  "message": "served from cache", "at": now()})
        return {**cached, "run_id": run_id}, True

    def initial() -> PipelineState:
        return PipelineState(scenario_id=scenario_id, application_id=application_id,
                             files=[str(f) for f in files],
                             processed_file=str(settings.data_dir / "processed" / f"{key}.parquet"))

    for agent in AGENTS:
        emit({"agent": agent, "state": "queued", "at": now()})
    if mode == "benchmark":  # warm-up first so neither measured run pays one-off import costs
        # These two only measure the other agents, so they must not spend LLM calls.
        silent = replace(settings, llm_mode="template_only")
        emit({"agent": "ingestion", "state": "queued", "at": now(), "step": "Warm-up pass, 1 of 3"})
        await execute("parallel", initial(), silent, lambda event: None)
        emit({"agent": "ingestion", "state": "queued", "at": now(), "step": "Timing a sequential run, 2 of 3"})
        baseline, wall = await execute("sequential", initial(), silent, lambda event: None)
        record_timing(settings, key, "sequential", agents_only(baseline, wall))
    graph_mode = "sequential" if mode == "sequential" else "parallel"
    state, wall = await execute(graph_mode, initial(), settings, emit)
    measured = record_timing(settings, key, graph_mode, agents_only(state, wall))

    sequential, parallel = measured.get("sequential"), measured.get("parallel")
    result = {
        **assemble(state), "run_id": run_id, "execution_mode": mode, "created_at": now(),
        "timings": {"agents": state.timings, "wall_ms": wall, "sequential_ms": sequential, "parallel_ms": parallel,
                    "speedup_x": round(sequential / parallel, 2) if sequential and parallel else None},
    }
    result = ResultPayload.model_validate(result).model_dump()
    # A template answer caused by an LLM failure is not cached, so the next run asks the LLM again.
    usable = ollama_up or any(name != "ollama" for name in names)
    advice = result["advisor_summary"]
    llm_failed = usable and advice["provider_used"] == "template" and advice["fallback_used"]
    if not state.errors and not llm_failed:
        cache.write_json(cached_path, result)
    return result, False
