"""RAG routes, mounted under /api/rag. The frontend's chat does not need them: /api/chat already uses RAG.
They are for inspecting what was retrieved, for the demo, and for other agents.

    GET  /api/rag/status                 index size and settings
    GET  /api/rag/search?run_id=..&q=..  passages, log lines and past incidents for a question
    POST /api/rag/reindex/{run_id}       rebuild one run's index
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Query

from app.config import get_settings
from app.rag import service
from app.rag.config import rag_settings

router = APIRouter(prefix="/rag", tags=["rag"])


def _run(run_id: str) -> tuple[dict, object]:
    from app import main  # imported here: main imports this module
    result = main.load_result(run_id)  # validates the id; 404/409 like the other routes
    return result, main.load_events(result)


def _enabled() -> None:
    if not rag_settings(get_settings()).enabled:
        raise HTTPException(503, "RAG is disabled (RAG_ENABLED=false)")


@router.get("/status")
def rag_status():
    return service.status(get_settings())


@router.get("/search")
async def search(run_id: str, q: str = Query(min_length=1, max_length=2000)):
    _enabled()
    result, events = await asyncio.to_thread(_run, run_id)
    context = await asyncio.to_thread(service.chat_context, q, [], result, events, get_settings())
    rows = events[events["event_id"].isin(context.log_ids)].set_index("event_id")
    lines = [{"event_id": e, "timestamp": rows.loc[e, "ts"].isoformat(timespec="milliseconds"),
              "level": rows.loc[e, "level"], "raw_line": str(rows.loc[e, "raw_line"])[:600]}
             for e in context.log_ids if e in rows.index]
    passages = [{k: p[k] for k in ("kind", "ref", "title", "body", "event_ids", "score", "similarity")}
                for p in context.passages]
    return {"run_id": run_id, "question": q, "passages": passages, "log_lines": lines,
            "past_incidents": context.past, "info": context.info}


@router.post("/reindex/{run_id}")
async def reindex(run_id: str):
    _enabled()
    result, events = await asyncio.to_thread(_run, run_id)
    return await asyncio.to_thread(service.index_run, result, events, get_settings(), True)
