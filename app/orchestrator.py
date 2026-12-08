"""Agent 0 - Orchestrator: LangGraph fan-out/fan-in, timeouts, retries, fallbacks, timings and caching.

    ingestion -> [ anomaly | correlation | metrics ] -> prediction -> advisor
"""
from __future__ import annotations

import asyncio
import logging
import multiprocessing
import time
import uuid
from collections.abc import Awaitable, Callable
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
from langgraph.graph import END, START, StateGraph

from app.agents import advisor, anomaly, correlation, ingestion, prediction
from app.config import Settings
from app.llm import client
from app.ml import loader, suite
from app.ml.features import add_flags
from app.state import PipelineState
from app.store import EVENT_COLUMNS, Store, to_json
from app.utils import cache, metrics, progress, scenarios
from contracts.schemas import ResultPayload

PIPELINE_VERSION = "10"  # bump when agent logic changes, so old cached results are ignored
AGENTS = ["ingestion", "anomaly", "correlation", "metrics", "prediction", "advisor"]
PARALLEL = ["anomaly", "correlation", "metrics"]
Emit = Callable[[dict], None]
log = logging.getLogger("logpulse.orchestrator")
# One writer, so saving never slows an agent down and the writes keep their order.
_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="logpulse-store")


def _journal_events(run_id: str, log_set: str, application_id: str, frame: pd.DataFrame) -> None:
    """Parsed lines for grounding, plus a short Kafka notice. A failure here is not fatal."""
    from app.bus import kafka_bus
    from app.config import get_settings
    from sqlite_store.db import save_parsed

    data_dir = get_settings().data_dir
    save_parsed(data_dir, log_set, application_id, frame)
    kafka_bus.publish(kafka_bus.TOPIC_PARSED, run_id, {
        "run_id": run_id, "log_set": log_set, "application_id": application_id, "events": len(frame)})


def _journal_agent(run_id: str, agent: str, status: str, duration_ms: float, output: str) -> None:
    from app.bus import kafka_bus
    from app.config import get_settings
    from sqlite_store.db import save_agent

    save_agent(get_settings().data_dir, run_id, agent, status, duration_ms, output)
    kafka_bus.publish(kafka_bus.TOPIC_AGENTS, run_id, {
        "run_id": run_id, "agent": agent, "status": status, "duration_ms": duration_ms, "output": output[:8000]})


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


def store_for(settings: Settings) -> Store:
    return Store(settings.data_dir / "db" / "logpulse.db")


class Recorder:
    """Saves what each agent hands on, as it finishes. A storage problem is logged, never fatal to a run."""

    def __init__(self, store: Store, run_id: str, log_set: str, application_id: str):
        self.store, self.run_id, self.log_set, self.application_id = store, run_id, log_set, application_id
        self.pending: list = []

    def __call__(self, agent: str, status: str, duration_ms: float, update: dict) -> None:
        try:
            if "events" in update:  # copied and serialised here, before later steps can change them
                frame = update["events"][list(EVENT_COLUMNS.values())].copy()
                self.pending.append(_writer.submit(self.store.save_events, self.log_set, self.application_id, frame))
                self.pending.append(_writer.submit(
                    _journal_events, self.run_id, self.log_set, self.application_id, frame))
            output = to_json({key: value for key, value in update.items() if key != "events"})
            self.pending.append(_writer.submit(self.store.save_agent_output, self.run_id, agent, status,
                                               duration_ms, output))
            self.pending.append(_writer.submit(
                _journal_agent, self.run_id, agent, status, duration_ms, output))
        except Exception:
            log.exception("could not record the %s agent of run %s", agent, self.run_id)

    async def flush(self) -> None:
        done = await asyncio.gather(*map(asyncio.wrap_future, self.pending), return_exceptions=True)
        for error in done:
            if isinstance(error, BaseException):
                log.error("could not save agent data of run %s: %r", self.run_id, error)


def build_graph(mode: str, settings: Settings, emit: Emit, record: Recorder | None = None):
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
                    if record:
                        record(name, "completed", duration, update)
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
            if record:
                record(name, "failed", duration, {"error": failure})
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


async def execute(mode: str, state: PipelineState, settings: Settings, emit: Emit,
                  record: Recorder | None = None) -> tuple[PipelineState, float]:
    started = time.perf_counter()
    final = PipelineState.model_validate(dict(await build_graph(mode, settings, emit, record).ainvoke(state)))
    wall = round((time.perf_counter() - started) * 1000, 1)
    return final, wall


def agents_only(state: PipelineState, wall: float) -> float:
    """Wall time without the Advisor: its LLM latency varies by seconds and is identical in both modes."""
    advisor_ms = sum(t["duration_ms"] for t in state.timings if t["agent"] == "advisor")
    return round(max(wall - advisor_ms, 0.1), 1)


@dataclass(frozen=True)
class Job:
    """One request, resolved to its inputs."""
    scenario_id: str
    application_id: str
    mode: str
    files: list[Path]
    key: str          # inputs, models and settings: the same key means the same analysis
    fingerprint: str  # what a saved result is looked up by
    log_set: str      # the log files alone: parsed lines are saved once per set
    llm_names: tuple[str, ...]
    ollama_up: bool


async def prepare(scenario_id: str, application_id: str | None, mode: str, settings: Settings) -> Job:
    """Raises ValueError for a scenario or application that has no data."""
    application_id, files = scenarios.files_for(settings.data_dir, scenario_id, application_id)
    key = input_key(files, settings)
    # Results written without a local model are kept apart, so they are not served once Ollama is up.
    names = tuple(p[0] for p in client.providers(settings))
    ollama_up = "ollama" in names and await client.ollama_available(settings)
    return Job(scenario_id, application_id, mode, files, key,
               fingerprint=f"{scenario_id}-{key}-{mode}{'-ollama' if ollama_up else ''}",
               log_set=cache.input_hash(files, PIPELINE_VERSION), llm_names=names, ollama_up=ollama_up)


def llm_failed(job: Job, result: dict) -> bool:
    """A language model was there to ask, and the answer is still the template."""
    usable = job.ollama_up or any(name != "ollama" for name in job.llm_names)
    advice = result["advisor_summary"]
    return usable and advice["provider_used"] == "template" and advice["fallback_used"]


def cached_events(result: dict) -> list[dict]:
    return [{"agent": timing["agent"], "state": timing["status"], "duration_ms": timing["duration_ms"],
             "message": "served from cache", "at": now()} for timing in result["timings"]["agents"]]


def load_events(scenario_id: str, application_id: str, settings: Settings) -> pd.DataFrame:
    """Rebuild Agent 1's table from Parquet, for questions asked after a run."""
    _, files = scenarios.files_for(settings.data_dir, scenario_id, application_id)
    path = settings.data_dir / "processed" / f"{input_key(files, settings)}.parquet"
    if not path.exists():  # inputs or settings changed since the run: parse again
        ingestion.run(files, path)
    return add_flags(pd.read_parquet(path).rename(columns={"timestamp": "ts"}))


async def explain_again(run_id: str, job: Job, previous: dict, settings: Settings, emit: Emit) -> dict | None:
    """Ask only the Advisor again about a saved analysis. None when the language model still cannot answer."""
    for event in cached_events(previous):
        if event["agent"] != "advisor":
            emit(event)
    emit({"agent": "advisor", "state": "running", "at": now(), "step": "Writing the explanation again"})
    started = time.perf_counter()
    events = await asyncio.to_thread(load_events, job.scenario_id, job.application_id, settings)
    base = {**previous, "errors": [e for e in previous["errors"] if not e.startswith("advisor: ")]}
    advice = await advisor.run(base, events, settings)
    duration = round((time.perf_counter() - started) * 1000, 1)
    emit({"agent": "advisor", "state": "completed", "duration_ms": duration, "at": now()})
    if advice["provider_used"] == "template" and advice["fallback_used"]:
        return None
    result = {
        **base, "run_id": run_id, "created_at": now(), "recommendations": advice["recommendations"],
        "advisor_summary": {"text": advice["summary"], "provider_used": advice["provider_used"],
                            "fallback_used": advice["fallback_used"]},
        "errors": [*base["errors"], *([f"advisor: {advice['note']}"] if advice.get("note") else [])],
    }
    result["evidence_events"] = evidence_events(result, events)
    return ResultPayload.model_validate(result).model_dump()


async def run_pipeline(run_id: str, scenario_id: str, application_id: str | None, mode: str,
                       use_cache: bool, settings: Settings, emit: Emit) -> tuple[dict, bool]:
    """Return (ResultPayload as dict, served_from_cache). A cached result keeps the run_id it was saved under."""
    job = await prepare(scenario_id, application_id, mode, settings)
    store = store_for(settings)
    saved = await asyncio.to_thread(store.find_reusable, job.fingerprint) if use_cache else None
    if saved and saved["retry_explanation"]:
        result = await explain_again(run_id, job, saved["result"], settings, emit)
        if result:
            await asyncio.to_thread(store.start_run, run_id, scenario_id, job.application_id, mode,
                                    job.fingerprint, job.log_set)
            await asyncio.to_thread(store.copy_agent_outputs, saved["run_id"], run_id)
            await asyncio.to_thread(store.finish_run, run_id, result, reusable=True)
            return result, False
        await asyncio.to_thread(store.explanation_tried, saved["run_id"])
        return saved["result"], True
    if saved:
        for event in cached_events(saved["result"]):
            emit(event)
        return saved["result"], True

    await asyncio.to_thread(store.start_run, run_id, scenario_id, job.application_id, mode,
                            job.fingerprint, job.log_set)
    try:
        return await analyse(run_id, job, store, settings, emit), False
    except Exception as error:
        await asyncio.to_thread(store.fail_run, run_id, f"{type(error).__name__}: {error}")
        raise


async def analyse(run_id: str, job: Job, store: Store, settings: Settings, emit: Emit) -> dict:
    mode, key = job.mode, job.key

    def initial() -> PipelineState:
        return PipelineState(scenario_id=job.scenario_id, application_id=job.application_id,
                             files=[str(f) for f in job.files],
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
    recorder = Recorder(store, run_id, job.log_set, job.application_id)
    state, wall = await execute(graph_mode, initial(), settings, emit, recorder)
    measured = record_timing(settings, key, graph_mode, agents_only(state, wall))

    sequential, parallel = measured.get("sequential"), measured.get("parallel")
    result = {
        **assemble(state), "run_id": run_id, "execution_mode": mode, "created_at": now(),
        "timings": {"agents": state.timings, "wall_ms": wall, "sequential_ms": sequential, "parallel_ms": parallel,
                    "speedup_x": round(sequential / parallel, 2) if sequential and parallel else None},
    }
    result = ResultPayload.model_validate(result).model_dump()
    await recorder.flush()
    # A run with a failed agent is kept but never reused. One whose language model failed is reused,
    # and the explanation alone is asked for again later.
    await asyncio.to_thread(store.finish_run, run_id, result, reusable=not state.errors,
                            explanation_pending=llm_failed(job, result))
    from app.rag import hooks as rag_hooks

    await rag_hooks.index_after_run(
        result, lambda payload: load_events(payload["scenario_id"], payload["application_id"], settings), settings)
    return result
