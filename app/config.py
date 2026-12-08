"""All settings come from environment variables / .env. Nothing secret lives in code."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")  # real environment variables win over the file


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    models_dir: Path
    llm_api_key: str = field(repr=False)
    llm_base_url: str
    llm_model: str
    llm_provider_name: str
    ollama_base_url: str
    ollama_model: str
    llm_timeout: float
    llm_concurrency: int
    agent_timeout: float
    agent_retries: int
    agent_executor: str
    window_seconds: int
    cors_origins: tuple[str, ...]
    llm_mode: str = "auto"          # auto | local_only | template_only
    llm_budget: float = 60.0        # all LLM work in one analysis
    llm_chat_budget: float = 45.0   # one chat turn; below the frontend's 60 s
    max_concurrent_runs: int = 4
    groq_api_key: str = field(default="", repr=False)
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_model: str = "openai/gpt-oss-20b"
    groq_timeout: float = 12.0
    live_listen: str = ""  # host:port for Hadoop nodes to send logs to, e.g. 0.0.0.0:8100; empty = off
    live_token: str = field(default="", repr=False)
    live_check_seconds: int = 30     # how often live jobs are checked
    live_cooldown_seconds: int = 120  # least time between two full analyses of one live job

    @property
    def live_enabled(self) -> bool:
        return bool(self.live_listen and self.live_token)

    @property
    def live_dir(self) -> Path:
        """Logs sent by Hadoop nodes, laid out like data/raw/Hadoop: <application>/<container>.log."""
        from app.utils.scenarios import live_dir

        return live_dir(self.data_dir)

    @property
    def db_path(self) -> Path:
        """The one SQLite file: results, parsed lines, agent traces, chat history and the retrieval index."""
        return self.data_dir / "db" / "logpulse.db"


def get_settings() -> Settings:
    """Read fresh each time so tests and restarts pick up changes."""
    provider = os.getenv("LLM_PROVIDER_NAME", "cursor").strip().lower()
    mode = os.getenv("LLM_MODE", "auto").strip().lower()
    return Settings(
        llm_mode=mode if mode in ("auto", "local_only", "template_only") else "template_only",  # a typo sends nothing
        llm_budget=float(os.getenv("LLM_BUDGET", "60")),
        llm_chat_budget=float(os.getenv("LLM_CHAT_BUDGET", "45")),
        max_concurrent_runs=int(os.getenv("MAX_CONCURRENT_RUNS", "4")),
        data_dir=Path(os.getenv("LOGPULSE_DATA_DIR") or ROOT / "data"),
        # The default models never saw the four demo applications. app/ml/models was trained on all 55.
        models_dir=Path(os.getenv("LOGPULSE_MODELS_DIR") or ROOT / "app" / "ml" / "models_holdout"),
        llm_api_key=os.getenv("LLM_API_KEY", "").strip(),
        llm_base_url=os.getenv("LLM_BASE_URL", "https://api.cursor.com").strip(),
        llm_model=os.getenv("LLM_MODEL", "grok-4.7").strip(),
        llm_provider_name=provider,
        ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1").strip(),
        ollama_model=os.getenv("OLLAMA_MODEL", "qwen2.5:7b-instruct").strip(),
        # Per upstream call. The Cursor SDK starts an agent, which is far slower than a chat completion.
        llm_timeout=float(os.getenv("LLM_TIMEOUT") or (45 if provider == "cursor" else 12)),
        llm_concurrency=int(os.getenv("LLM_CONCURRENCY", "2")),
        agent_timeout=float(os.getenv("AGENT_TIMEOUT", "120")),  # must stay above llm_budget
        agent_retries=int(os.getenv("AGENT_RETRIES", "1")),
        agent_executor=os.getenv("AGENT_EXECUTOR", "process").strip().lower(),
        window_seconds=int(os.getenv("WINDOW_SECONDS", "30")),
        cors_origins=tuple(o.strip() for o in os.getenv(
            "CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(",") if o.strip()),
        groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
        groq_base_url=os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1").strip(),
        groq_model=os.getenv("GROQ_MODEL", "openai/gpt-oss-20b").strip(),
        groq_timeout=float(os.getenv("GROQ_TIMEOUT", "12")),
        live_listen=os.getenv("LIVE_LISTEN", "").strip(),
        live_token=os.getenv("LIVE_TOKEN", "").strip(),
        live_check_seconds=max(1, int(os.getenv("LIVE_CHECK_SECONDS", "30"))),
        live_cooldown_seconds=max(0, int(os.getenv("LIVE_COOLDOWN_SECONDS", "120"))),
    )
