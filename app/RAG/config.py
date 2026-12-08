"""RAG settings. Everything comes from environment variables / .env, like app.config."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from app.config import Settings


def _flag(name: str, default: bool) -> bool:
    value = os.getenv(name)
    return default if value is None else value.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class RagSettings:
    enabled: bool
    db_path: Path            # the shared LogPulse SQLite file; RAG only touches tables named rag_*
    embedder: str            # auto | hashing | ollama
    embed_model: str         # Ollama embedding model, used when embedder is auto or ollama
    ollama_url: str          # OpenAI-compatible base URL, e.g. http://localhost:11434/v1
    lines: int               # log lines handed to the Advisor per question
    passages: int            # agent-output passages handed to the Advisor per question
    past_incidents: bool     # also retrieve similar incidents from other analysed applications
    embed_timeout: float


def rag_settings(settings: Settings) -> RagSettings:
    embedder = os.getenv("RAG_EMBEDDER", "auto").strip().lower()
    if embedder not in ("auto", "hashing", "ollama"):
        embedder = "hashing"
    if settings.llm_mode == "template_only":  # the operator asked for no model calls at all
        embedder = "hashing"
    from sqlite_store.db import database_path

    return RagSettings(
        enabled=_flag("RAG_ENABLED", True),
        db_path=database_path(settings.data_dir),
        embedder=embedder,
        embed_model=os.getenv("RAG_EMBED_MODEL", "nomic-embed-text").strip(),
        ollama_url=os.getenv("RAG_OLLAMA_URL", settings.ollama_base_url).strip(),
        lines=int(os.getenv("RAG_LINES", "12")),
        passages=int(os.getenv("RAG_PASSAGES", "6")),
        past_incidents=_flag("RAG_PAST_INCIDENTS", True),
        embed_timeout=float(os.getenv("RAG_EMBED_TIMEOUT", "8")),
    )
