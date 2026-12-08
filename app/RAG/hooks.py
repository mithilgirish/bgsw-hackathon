"""The only two places the rest of LogPulse calls RAG. Both never raise: RAG problems must not break a run or chat."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

import pandas as pd

from app.config import Settings
from app.rag import service
from app.rag.config import rag_settings

log = logging.getLogger("logpulse.rag")
MAX_LINES = 20  # log lines in one chat prompt (RAG hits first, then the agents' key evidence)


async def index_after_run(result: dict, load_events: Callable[[dict], pd.DataFrame], settings: Settings) -> None:
    """Called once a run's result is saved: store it in the RAG index in the background."""
    if not rag_settings(settings).enabled:
        return
    try:
        events = await asyncio.to_thread(load_events, result)
        await asyncio.to_thread(service.index_run, result, events, settings)
    except Exception:  # chat indexes lazily if this failed
        log.warning("RAG indexing failed for run %s", result.get("run_id"), exc_info=True)


async def chat_retrieval(message: str, history: list[dict], result: dict, events: pd.DataFrame, settings: Settings,
                         agent_evidence: list[str], fallback: Callable[[], list[str]],
                         ) -> tuple[list[str], str, dict]:
    """(ranked event_ids, retrieved-context block for the prompt, info). Falls back to the keyword retriever."""
    if rag_settings(settings).enabled:
        try:
            context = await asyncio.to_thread(service.chat_context, message, history, result, events, settings)
            ids = list(dict.fromkeys(context.log_ids + agent_evidence))[:MAX_LINES]
            return ids, service.prompt_block(context), {"retriever": "rag", **context.info}
        except Exception:
            log.warning("RAG retrieval failed; using keyword retrieval", exc_info=True)
    return fallback(), "", {"retriever": "keyword"}
