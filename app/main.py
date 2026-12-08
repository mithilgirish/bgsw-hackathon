"""FastAPI backend. Every route is served at /api/... and at the root.

    uvicorn app.main:app

(On Windows, leave out --reload: it uses an event loop that cannot start the Cursor SDK's helper process.)
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import uuid
from contextlib import asynccontextmanager
from weakref import WeakKeyDictionary

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from app import orchestrator
from app.agents import advisor
from app.config import get_settings
from app.live.watcher import Watcher
from app.llm import client
from app.ml import suite
from app.store import Store
from app.utils import cache, scenarios
from contracts.schemas import (
    ChatRequest,
    ChatResponse,
    DecisionRequest,
    DecisionResponse,
    Health,
    LiveDetectionRequest,
    LiveStatus,
    ResultPayload,
    RunRequest,
    RunResponse,
    Scenario,
    StatusEvent,
    StatusResponse,
)

log = logging.getLogger("logpulse")
router = APIRouter()
RUNS: dict[str, dict] = {}  # run_id -> {state, events, error}: live progress; results are in the store
IN_FLIGHT: dict[str, str] = {}  # fingerprint -> run_id, so the same analysis is not run twice at once
_tasks: set[asyncio.Task] = set()
LATEST: list[str] = []
MAX_REMEMBERED_RUNS = 200
_slots: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = WeakKeyDictionary()


def forget_old_runs() -> None:
    finished = [run_id for run_id, record in RUNS.items() if record["state"] != "running"]
    for run_id in finished[:max(len(RUNS) - MAX_REMEMBERED_RUNS, 0)]:
        del RUNS[run_id]


def check_id(run_id: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise HTTPException(404, "Unknown run_id")
    return run_id


def store() -> Store:
    return orchestrator.store_for(get_settings())


def load_result(run_id: str) -> dict:
    record = RUNS.get(check_id(run_id))
    if record:
        run_id = record.get("same_as", run_id)
    stored = store().get_run(run_id)
    if stored and stored["result"]:
        return stored["result"]
    if record and record["state"] == "running":
        raise HTTPException(409, "Run is still in progress")
    error = (record or stored or {}).get("error")
    if error:
        raise HTTPException(500, error)
    raise HTTPException(404, "Unknown run_id")


@router.get("/health", response_model=Health)
async def health():
    settings = get_settings()
    data = bool(scenarios.catalogue(settings.data_dir))
    return {
        "status": "ok" if data else "degraded", "data_available": data,
        "models_loaded": {"deeplog_suite": suite.status(settings.models_dir)},
        "llm_provider": settings.llm_provider_name, "llm_configured": bool(settings.llm_api_key),
        "ollama_available": await client.ollama_available(settings),
    }


@router.get("/scenarios", response_model=list[Scenario])
def list_scenarios():
    return scenarios.catalogue(get_settings().data_dir)


@router.post("/run", response_model=RunResponse)
async def start_run(request: RunRequest):
    return await launch(request)


async def launch(request: RunRequest) -> dict:
    """Start (or reuse) an analysis. Also used by the live watcher when it raises an alert."""
    settings = get_settings()
    try:
        job = await orchestrator.prepare(request.scenario_id, request.application_id, request.execution_mode, settings)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    if request.use_cache:
        saved = await asyncio.to_thread(store().find_reusable, job.fingerprint)
        if saved and not saved["retry_explanation"]:  # analysed before: hand back the same run, compute nothing
            LATEST[:] = [saved["run_id"]]
            return {"run_id": saved["run_id"], "state": "completed", "cached": True}
        if running := IN_FLIGHT.get(job.fingerprint):
            LATEST[:] = [running]
            return {"run_id": running, "state": "running", "cached": False}
    run_id = IN_FLIGHT[job.fingerprint] = uuid.uuid4().hex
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
                result, _ = await orchestrator.run_pipeline(
                    run_id, request.scenario_id, request.application_id, request.execution_mode,
                    request.use_cache, settings, publish)
            if result["run_id"] != run_id:  # answered by a saved analysis after all
                record["same_as"] = result["run_id"]
            record["state"] = "completed"
        except Exception as error:
            log.exception("run %s failed", run_id)
            record["state"], record["error"] = "failed", f"{type(error).__name__}: {error}"[:300]
        finally:
            if IN_FLIGHT.get(job.fingerprint) == run_id:
                del IN_FLIGHT[job.fingerprint]

    task = asyncio.create_task(work())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return {"run_id": run_id, "state": "running", "cached": False}


def status_of(run_id: str) -> dict:
    record = RUNS.get(check_id(run_id))
    if record:
        return {"run_id": run_id, "state": record["state"], "events": record["events"]}
    stored = store().get_run(run_id)  # finished before a restart, or reused from an earlier one
    if stored is None:
        raise HTTPException(404, "Unknown run_id")
    events = [StatusEvent.model_validate(event).model_dump()
              for event in (orchestrator.cached_events(stored["result"]) if stored["result"] else [])]
    return {"run_id": run_id, "state": stored["state"], "events": events}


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
    decisions = store().decisions(result["run_id"])
    for recommendation in result["recommendations"]:
        recommendation["decision"] = decisions.get(recommendation["id"], "pending")
    return result


@router.get("/results/{run_id}", response_model=ResultPayload)
def results(run_id: str, request: Request):
    """The result with an ETag, so a browser that already holds it downloads nothing."""
    body = ResultPayload.model_validate(with_decisions(load_result(run_id))).model_dump_json()
    tag = f'"{hashlib.sha256(body.encode()).hexdigest()[:32]}"'
    headers = {"ETag": tag, "Cache-Control": "private, no-cache"}
    if request.headers.get("if-none-match", "").removeprefix("W/") == tag:
        return Response(status_code=304, headers=headers)
    return Response(body, media_type="application/json", headers=headers)


@router.get("/results", response_model=ResultPayload)
def latest_results(request: Request):
    return results(latest(), request)


@router.post("/chat", response_model=ChatResponse)
async def chat(request: ChatRequest):
    result = load_result(request.run_id)
    events = await asyncio.to_thread(
        orchestrator.load_events, result["scenario_id"], result["application_id"], get_settings())
    history = [turn.model_dump() for turn in request.history]
    answer = await advisor.chat(request.message, history, result, events, get_settings())
    await asyncio.to_thread(store().add_chat, result["run_id"], request.message, answer)
    return answer


@router.post("/recommendations/{recommendation_id}/decision", response_model=DecisionResponse)
def decide(recommendation_id: str, request: DecisionRequest):
    result = load_result(request.run_id)
    if recommendation_id not in {r["id"] for r in result["recommendations"]}:
        raise HTTPException(404, "Unknown recommendation")
    store().add_decision(result["run_id"], recommendation_id, request.decision)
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


# ------------------------------------------------------------------ live jobs from Hadoop nodes

WATCHER: Watcher | None = None


async def launch_live(application_id: str) -> str:
    started = await launch(RunRequest(scenario_id="live", application_id=application_id))
    return started["run_id"]


def alert_view(alert: dict) -> dict:
    """The alert with where its analysis is. A finished one is final, so it is looked up only once."""
    if "state" in alert:
        return alert
    record = RUNS.get(alert["run_id"])
    if record and record["state"] == "running":
        return {**alert, "state": "analysing"}
    stored = store().get_run(record.get("same_as", alert["run_id"]) if record else alert["run_id"])
    if stored and stored["result"]:
        summary = stored["result"]["summary"]
        alert.update(state="completed", health=summary["health"], failure_type=summary["predicted_failure_type"],
                     node=summary["highest_risk_node"])
    elif stored is None or stored["state"] == "failed" or (record and record["state"] == "failed"):
        alert.update(state="failed")
    else:
        return {**alert, "state": "analysing"}
    return alert


def live_status() -> dict:
    from app.live import server as live_server

    settings = get_settings()
    watcher = WATCHER
    return LiveStatus.model_validate({
        "enabled": watcher is not None, "detecting": bool(watcher and watcher.detecting),
        "listening": live_server.listening,
        "check_seconds": settings.live_check_seconds,
        "applications": watcher.applications() if watcher else [],
        "alerts": [alert_view(a) for a in watcher.alerts] if watcher else [],
    }).model_dump()


@router.get("/live/status", response_model=LiveStatus)
def get_live_status():
    return live_status()


@router.post("/live/detection", response_model=LiveStatus)
def set_live_detection(request: LiveDetectionRequest):
    """Pause or resume the 30 s check. Nodes keep sending while it is paused; nothing they send is lost."""
    if WATCHER is None:
        raise HTTPException(409, "Live logs are off: set LIVE_LISTEN and LIVE_TOKEN on the server.")
    WATCHER.detect(request.enabled)
    return live_status()


@router.get("/live/stream", response_model=LiveStatus)
async def live_stream(request: Request):
    """Server-Sent Events: the live status whenever it changes, and a heartbeat so proxies keep the line open."""
    async def events():
        last, quiet = None, 0.0
        while not await request.is_disconnected():
            current = json.dumps(await asyncio.to_thread(live_status))
            if current != last:
                yield f"event: status\ndata: {current}\n\n"
                last, quiet = current, 0.0
            elif quiet >= 15:
                yield ": still here\n\n"
                quiet = 0.0
            await asyncio.sleep(1)
            quiet += 1

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})


@asynccontextmanager
async def lifespan(app: FastAPI):
    await asyncio.to_thread(store().mark_interrupted)  # also creates the database on first start
    from app.bus import kafka_bus

    kafka_bus.ensure_started()  # returns at once; ZooKeeper and Kafka catch up in the background
    await asyncio.to_thread(orchestrator.warm_up, get_settings())  # so the first run is not slowed
    from app.live import server as live_server

    settings = get_settings()
    stop_live = await asyncio.to_thread(live_server.start, settings)
    global WATCHER
    watching = None
    if settings.live_enabled:
        WATCHER = Watcher(settings, launch_live, settings.live_check_seconds, settings.live_cooldown_seconds)
        watching = asyncio.create_task(WATCHER.run())
    yield
    if watching:
        watching.cancel()
    WATCHER = None
    if stop_live:
        await asyncio.to_thread(stop_live)
    kafka_bus.shutdown()
    orchestrator.shutdown()


class ReportErrors:
    """Answer an unexpected error in JSON. The page reads a plain-text 5xx as "nothing is listening".

    Plain ASGI, so progress streams are untouched, and inside CORS, so another origin can read the answer.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        started = False

        async def track(message):
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, receive, track)
        except Exception as error:
            if scope["type"] != "http" or started:  # startup failed, or half an answer is already out
                raise
            log.exception("%s %s failed", scope["method"], scope["path"])
            # The type only: a message can hold file paths.
            detail = f"The backend hit an error ({type(error).__name__}). Its log has the details."
            await JSONResponse({"detail": detail}, status_code=500)(scope, receive, send)


def create_app() -> FastAPI:
    app = FastAPI(title="LogPulse", description="Predictive incident intelligence (backend)", version="2.0",
                  lifespan=lifespan)
    app.add_middleware(ReportErrors)  # added first, so CORS wraps it
    app.add_middleware(CORSMiddleware, allow_origins=list(get_settings().cors_origins),
                       allow_methods=["GET", "POST"], allow_headers=["*"], expose_headers=["ETag"])
    from app.rag.api import router as rag_router

    app.include_router(router, prefix="/api")
    app.include_router(rag_router, prefix="/api")
    app.include_router(router, include_in_schema=False)
    return app


app = create_app()
