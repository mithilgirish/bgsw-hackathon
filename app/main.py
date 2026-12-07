"""FastAPI backend. Every route is served at /api/... and at the root.

    uvicorn app.main:app

(On Windows, leave out --reload: it uses an event loop that cannot start the Cursor SDK's helper process.)
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from weakref import WeakKeyDictionary

import pandas as pd
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from app import orchestrator
from app.agents import advisor
from app.config import get_settings
from app.llm import client
from app.ml import loader, suite
from app.ml.features import add_flags
from app.utils import cache, scenarios
from contracts.schemas import (
    ChatRequest,
    ChatResponse,
    DecisionRequest,
    DecisionResponse,
    Health,
    ResultPayload,
    RunRequest,
    RunResponse,
    Scenario,
    StatusEvent,
    StatusResponse,
)

log = logging.getLogger("logpulse")
router = APIRouter()
RUNS: dict[str, dict] = {}  # run_id -> {state, events, error}; finished results live on disk
_tasks: set[asyncio.Task] = set()
LATEST: list[str] = []
MAX_REMEMBERED_RUNS = 200
MAX_STORED_RESULTS = 200  # result files kept on disk; older runs are deleted
_slots: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = WeakKeyDictionary()
_decision_lock = threading.Lock()  # sync routes run on several threads


def forget_old_runs() -> None:
    finished = [run_id for run_id, record in RUNS.items() if record["state"] != "running"]
    for run_id in finished[:max(len(RUNS) - MAX_REMEMBERED_RUNS, 0)]:
        del RUNS[run_id]


def prune_results(directory: Path, keep: int = MAX_STORED_RESULTS) -> None:
    """Every run writes a result file, so without this the data folder grows for ever."""
    def age(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:  # removed by another run meanwhile
            return 0.0

    stored = sorted(directory.glob("run-*.json"), key=age)
    for path in stored[:max(len(stored) - keep, 0)]:
        run_id = path.stem.removeprefix("run-")
        for name in (path.name, f"chat-{run_id}.json", f"decisions-{run_id}.json"):
            try:
                (directory / name).unlink(missing_ok=True)
            except OSError:  # still open elsewhere: the next run removes it
                pass


def check_id(run_id: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise HTTPException(404, "Unknown run_id")
    return run_id


def result_path(run_id: str) -> Path:
    return orchestrator.cache_dir(get_settings()) / f"run-{check_id(run_id)}.json"


def load_result(run_id: str) -> dict:
    result = cache.read_json(result_path(run_id))
    if result is None:
        run = RUNS.get(run_id)
        if run and run["state"] == "running":
            raise HTTPException(409, "Run is still in progress")
        if run and run["state"] == "failed":
            raise HTTPException(500, run["error"])
        raise HTTPException(404, "Unknown run_id")
    return result


def load_events(result: dict) -> pd.DataFrame:
    """Rebuild Agent 1's table from Parquet for chat."""
    settings = get_settings()
    application, files = scenarios.files_for(settings.data_dir, result["scenario_id"], result["application_id"])
    path = settings.data_dir / "processed" / f"{orchestrator.input_key(files, settings)}.parquet"
    if not path.exists():  # inputs or settings changed since the run: parse again
        from app.agents import ingestion
        ingestion.run(files, path)
    frame = pd.read_parquet(path).rename(columns={"timestamp": "ts"})
    return add_flags(frame)


@router.get("/health", response_model=Health)
async def health():
    settings = get_settings()
    slots = {"classifier": loader.classifier_path(settings.models_dir),
             "early_warning": settings.models_dir / loader.EARLY_WARNING,
             "isoforest": settings.models_dir / loader.ISOFOREST}
    data = bool(scenarios.catalogue(settings.data_dir))
    return {
        "status": "ok" if data else "degraded", "data_available": data,
        "models_loaded": {"deeplog_suite": suite.status(settings.models_dir),
                          **{name: loader.load_bundle(path)[1] for name, path in slots.items()}},
        "llm_provider": settings.llm_provider_name, "llm_configured": bool(settings.llm_api_key),
        "ollama_available": await client.ollama_available(settings), "use_jev": settings.use_jev,
    }


@router.get("/scenarios", response_model=list[Scenario])
def list_scenarios():
    return scenarios.catalogue(get_settings().data_dir)


@router.post("/run", response_model=RunResponse)
async def start_run(request: RunRequest):
    settings = get_settings()
    try:
        scenarios.files_for(settings.data_dir, request.scenario_id, request.application_id)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    run_id = uuid.uuid4().hex
    forget_old_runs()
    record = RUNS[run_id] = {"state": "running", "events": [], "error": None}
    slots = _slots.setdefault(asyncio.get_running_loop(), asyncio.Semaphore(settings.max_concurrent_runs))
    LATEST[:] = [run_id]

    def publish(event: dict) -> None:  # the stream sends these as they are, so fill in every contract field
        record["events"].append(StatusEvent.model_validate(event).model_dump())

    async def work() -> None:
        if slots.locked():  # say why nothing is happening yet
            publish({"agent": "ingestion", "state": "queued", "step": "Waiting for an earlier run to finish",
                     "at": orchestrator.now()})
        try:
            async with slots:  # extra runs wait their turn instead of competing for the workers
                result, record["cached"] = await orchestrator.run_pipeline(
                    run_id, request.scenario_id, request.application_id, request.execution_mode,
                    request.use_cache, settings, publish)
            cache.write_json(result_path(run_id), result)
            prune_results(orchestrator.cache_dir(settings))
            record["state"] = "completed"
        except Exception as error:
            log.exception("run %s failed", run_id)
            record["state"], record["error"] = "failed", f"{type(error).__name__}: {error}"[:300]

    task = asyncio.create_task(work())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    await asyncio.sleep(0.05)  # a cache hit finishes immediately and can say so
    return {"run_id": run_id, "state": record["state"], "cached": record.get("cached", False)}


def status_of(run_id: str) -> dict:
    record = RUNS.get(check_id(run_id))
    if record:
        return {"run_id": run_id, "state": record["state"], "events": record["events"]}
    if result_path(run_id).exists():  # finished before a restart
        return {"run_id": run_id, "state": "completed", "events": []}
    raise HTTPException(404, "Unknown run_id")


@router.get("/status/{run_id}", response_model=StatusResponse)
async def status(run_id: str, request: Request, stream: bool = False):
    """JSON by default; Server-Sent Events with `Accept: text/event-stream` or `?stream=true`."""
    snapshot = status_of(run_id)
    if not (stream or "text/event-stream" in request.headers.get("accept", "")):
        return snapshot

    async def events():
        sent = 0
        while True:
            current = status_of(run_id)
            for event in current["events"][sent:]:
                yield f"event: agent\ndata: {json.dumps(event)}\n\n"
            sent = len(current["events"])
            if current["state"] != "running":
                yield f"event: done\ndata: {json.dumps({'run_id': run_id, 'state': current['state']})}\n\n"
                return
            if await request.is_disconnected():
                return
            await asyncio.sleep(0.1)

    # no-transform stops a proxy (including the frontend's) from compressing, which would hold events back.
    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})


def latest() -> str:
    if not LATEST:
        raise HTTPException(404, "No run yet")
    return LATEST[0]


@router.get("/status", response_model=StatusResponse)
def latest_status():
    return status_of(latest())


def with_decisions(result: dict) -> dict:
    decisions = cache.read_json(orchestrator.cache_dir(get_settings()) / f"decisions-{result['run_id']}.json", {})
    for recommendation in result["recommendations"]:
        recommendation["decision"] = (decisions or {}).get(recommendation["id"], "pending")
    return result


@router.get("/results/{run_id}", response_model=ResultPayload)
def results(run_id: str):
    return with_decisions(load_result(run_id))


@router.get("/results", response_model=ResultPayload)
def latest_results():
    return results(latest())


@router.post("/chat", response_model=ChatResponse)
async def chat(request: ChatRequest):
    result = load_result(request.run_id)
    events = await asyncio.to_thread(load_events, result)
    history = [turn.model_dump() for turn in request.history]
    answer = await advisor.chat(request.message, history, result, events, get_settings())
    path = orchestrator.cache_dir(get_settings()) / f"chat-{request.run_id}.json"
    saved = cache.read_json(path, []) or []
    saved += [{"role": "user", "content": request.message}, {"role": "assistant", "content": answer["answer"]}]
    cache.write_json(path, saved)
    return answer


@router.post("/recommendations/{recommendation_id}/decision", response_model=DecisionResponse)
def decide(recommendation_id: str, request: DecisionRequest):
    result = load_result(request.run_id)
    if recommendation_id not in {r["id"] for r in result["recommendations"]}:
        raise HTTPException(404, "Unknown recommendation")
    path = orchestrator.cache_dir(get_settings()) / f"decisions-{request.run_id}.json"
    with _decision_lock:
        decisions = cache.read_json(path, {}) or {}
        decisions[recommendation_id] = request.decision
        cache.write_json(path, decisions)
    return {"recommendation_id": recommendation_id, "decision": request.decision,
            "note": "Recorded only. LogPulse never executes actions."}


@router.get("/evaluation")
def evaluation():
    """data/artifacts/evaluation_report.json with `runtime` filled from measured runs."""
    settings = get_settings()
    report = cache.read_json(settings.data_dir / "artifacts" / "evaluation_report.json")
    if report is None:
        raise HTTPException(404, "No report yet. Run: python -m app.ml.evaluate_all")
    runtimes = cache.read_json(orchestrator.cache_dir(settings) / "runtimes.json", {}) or {}
    both = [r for r in runtimes.values() if "sequential" in r and "parallel" in r]
    if both:
        sequential = sum(r["sequential"] for r in both) / len(both)
        parallel = sum(r["parallel"] for r in both) / len(both)
        report["runtime"] = {"status": "ok", "sequential_ms": round(sequential, 1),
                             "parallel_ms": round(parallel, 1), "speedup_x": round(sequential / parallel, 2)}
    return JSONResponse(report)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await asyncio.to_thread(orchestrator.warm_up, get_settings())  # so the first run is not slowed
    yield
    orchestrator.shutdown()


def create_app() -> FastAPI:
    app = FastAPI(title="LogPulse", description="Predictive incident intelligence (backend)", version="2.0",
                  lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=list(get_settings().cors_origins),
                       allow_methods=["GET", "POST"], allow_headers=["*"])
    app.include_router(router, prefix="/api")
    app.include_router(router, include_in_schema=False)
    return app


app = create_app()
