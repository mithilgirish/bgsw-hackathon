"""FastAPI app. Run state lives in memory, so run a single Uvicorn worker."""

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from app.agents.anomaly import load_baseline
from app.agents.ingestion import files_hash
from app.config import get_settings
from app.orchestrator import run_pipeline, scenarios
from contracts.schemas import (
    ErrorBody,
    ErrorResponse,
    HealthResponse,
    ResultPayload,
    RunRequest,
    RunResponse,
    Scenario,
    StatusEvent,
)

log = logging.getLogger("logpulse")


@dataclass
class Run:
    events: list[StatusEvent] = field(default_factory=list)
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    result: ResultPayload | None = None
    error: str | None = None
    task: asyncio.Task | None = None

    @property
    def finished(self) -> bool:
        return self.result is not None or self.error is not None

    def emit(self, event: StatusEvent) -> None:
        self.events.append(event)
        self.changed.set()
        self.changed = asyncio.Event()


runs: dict[str, Run] = {}
cache: dict[tuple, str] = {}
router = APIRouter()


@router.get("/health")
def health() -> HealthResponse:
    settings = get_settings()
    baseline = load_baseline(settings.artifacts_dir / "baseline.json")
    return HealthResponse(
        status="ok" if settings.data_dir.exists() else "degraded",
        models_loaded=[] if baseline.version == "stub" else [baseline.version],
        stub_models=["agent2_classifier", "agent4_early_warning"],
        llm_mode=settings.llm_mode,
        llm_provider="template",
        ollama_available=False,
        use_jev=settings.use_jev,
    )


@router.get("/scenarios")
def list_scenarios() -> list[Scenario]:
    return list(scenarios().values())


@router.post("/run", status_code=202)
async def start_run(request: RunRequest) -> RunResponse:
    settings = get_settings()
    if request.as_of and request.as_of.tzinfo is None:
        request.as_of = request.as_of.replace(tzinfo=UTC)
    app_dir = settings.data_dir / scenarios()[request.scenario_id].application_id
    if not app_dir.is_dir():
        raise HTTPException(503, "Dataset not found. See README for the download step.")
    loop = asyncio.get_running_loop()
    key = (
        request.scenario_id,
        await loop.run_in_executor(None, files_hash, app_dir),
        request.as_of,
        request.execution_mode,
        load_baseline(settings.artifacts_dir / "baseline.json").version,
    )
    previous = cache.get(key)
    if previous and not request.force and not runs[previous].error:
        return RunResponse(run_id=previous, cached=True)

    run_id = uuid.uuid4().hex[:12]
    run = runs[run_id] = Run()
    cache[key] = run_id

    async def execute() -> None:
        try:
            run.result = await run_pipeline(run_id, request, run.emit)
        except ValueError as error:
            run.error = str(error)
        except Exception:
            log.exception("run %s failed", run_id)
            run.error = "Pipeline failed"
        run.emit(StatusEvent(
            run_id=run_id, agent="pipeline", state="failed" if run.error else "done",
            message=run.error or "complete", timestamp=datetime.now(UTC),
        ))

    run.task = asyncio.create_task(execute())
    return RunResponse(run_id=run_id, cached=False)


def _find(run_id: str) -> Run:
    if run_id not in runs:
        raise HTTPException(404, "Unknown run_id")
    return runs[run_id]


@router.get("/status/{run_id}", response_model=None)
async def status(run_id: str, request: Request) -> StreamingResponse | list[StatusEvent]:
    run = _find(run_id)
    if "text/event-stream" not in request.headers.get("accept", ""):
        return run.events

    async def stream():
        sent = 0
        while True:
            changed = run.changed
            while sent < len(run.events):
                yield f"data: {run.events[sent].model_dump_json()}\n\n"
                sent += 1
            if run.finished and run.events and run.events[-1].agent == "pipeline":
                return
            try:
                await asyncio.wait_for(changed.wait(), timeout=15)
            except TimeoutError:
                yield ": keep-alive\n\n"

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"}
    )


@router.get("/results/{run_id}")
def results(run_id: str) -> ResultPayload:
    run = _find(run_id)
    if run.error:
        raise HTTPException(422, run.error)
    if not run.result:
        raise HTTPException(409, "Run is still in progress")
    return run.result


def _error(status_code: int, code: str, message: str) -> JSONResponse:
    body = ErrorResponse(error=ErrorBody(code=code, message=message))
    return JSONResponse(body.model_dump(), status_code=status_code)


def create_app() -> FastAPI:
    app = FastAPI(title="LogPulse", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in get_settings().cors_origins.split(",") if o.strip()],
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )
    app.include_router(router, prefix="/api")
    app.include_router(router, include_in_schema=False)

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, error: HTTPException):
        return _error(error.status_code, f"http_{error.status_code}", str(error.detail))

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, error: RequestValidationError):
        first = error.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        return _error(422, "invalid_request", f"{where}: {first['msg']}")

    return app


app = create_app()
