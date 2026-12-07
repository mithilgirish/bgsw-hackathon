"""LogPulse model API — thin FastAPI wrapper around LogPulsePredictor.

Run from the project root:
    uvicorn src.api:app --port 8000          (docs at http://localhost:8000/docs)
or:
    python src/api.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

SRC = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("LOGPULSE_ROOT", SRC.parent))
sys.path.insert(0, str(SRC))
from logpulse_common import load_json  # noqa: E402
from logpulse_inference import LogPulsePredictor, summarize_for_llm  # noqa: E402

app = FastAPI(title="LogPulse model API", version="1.0")
predictor = LogPulsePredictor(ROOT / "models", ROOT / "data" / "raw" / "templates" / "Hadoop_templates.csv")


class ContainerRequest(BaseModel):
    container_id: str = Field(..., examples=["application_1445182159119_0019/container_1445182159119_0019_01_000003"])
    events: list[int] = Field(..., description="event-template IDs in log order")
    partial: bool = Field(False, description="True while the log is still being written (early-warning model)")


class JobRequest(BaseModel):
    app_id: str
    containers: dict[str, list[int]] = Field(..., description="{container_id: [event IDs]}")
    partial: bool = False
    include_containers: bool = Field(True, description="return every container's full result")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/models/info")
def models_info():
    return load_json(ROOT / "models" / "model_card.json")


@app.post("/api/analyze/container")
def analyze_container(req: ContainerRequest):
    try:
        return predictor.analyze_container(req.container_id, req.events, req.partial)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@app.post("/api/analyze/job")
def analyze_job(req: JobRequest):
    try:
        res = predictor.analyze_job(req.app_id, req.containers, req.partial)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    res["advisor_context"] = summarize_for_llm(res)
    if not req.include_containers:
        res.pop("containers")
    return res


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
