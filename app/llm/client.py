"""Primary provider -> Ollama -> caller's template. Switch providers in .env only.

LLM_PROVIDER_NAME=cursor goes through the Cursor SDK (cursor_client.py); any other name is treated as
an OpenAI-compatible API at LLM_BASE_URL.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from weakref import WeakKeyDictionary

import httpx
from openai import AsyncOpenAI

from app.config import Settings
from app.utils.progress import report

log = logging.getLogger("logpulse.llm")
_semaphores: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = WeakKeyDictionary()


@dataclass
class Reply:
    data: dict | None
    provider: str = "template"
    fallback_used: bool = True
    error: str | None = None


def providers(settings: Settings, *, prefer: str | None = None) -> list[tuple[str, str, str, str]]:
    """(name, base_url, api_key, model) in the order they are tried.

    The usual order is the primary provider (Grok), then Groq, then Ollama.
    `prefer="groq"` puts Groq first. That is what the Advisor and its chat use.
    Either way, a failure (timeout, rate limit, quota, bad JSON) tries the next one.
    `local_only` never leaves the machine, so Groq and Grok are both left out.
    """
    chain = []
    if settings.llm_mode == "template_only":
        return chain
    if settings.llm_mode == "auto":  # local_only sends nothing outside
        if settings.llm_api_key:
            chain.append((settings.llm_provider_name, settings.llm_base_url, settings.llm_api_key, settings.llm_model))
        if settings.groq_api_key:
            chain.append(("groq", settings.groq_base_url, settings.groq_api_key, settings.groq_model))
    if settings.ollama_base_url:
        chain.append(("ollama", settings.ollama_base_url, "ollama", settings.ollama_model))
    if prefer:
        chain.sort(key=lambda item: 0 if item[0] == prefer else 1)
    return chain


async def ollama_problem(settings: Settings) -> str | None:
    """None when the local server is up and has the configured model, otherwise what is wrong."""
    if not settings.ollama_base_url:
        return "not configured"
    try:
        async with httpx.AsyncClient(timeout=1.0) as http:
            response = await http.get(settings.ollama_base_url.rstrip("/") + "/models")
        installed = {entry["id"] for entry in response.raise_for_status().json()["data"] or []}
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return "not reachable"
    model = settings.ollama_model
    if model in installed or f"{model}:latest" in installed:
        return None
    return f"model '{model}' is not installed (ollama pull {model}, or set OLLAMA_MODEL)"


async def ollama_available(settings: Settings) -> bool:
    return await ollama_problem(settings) is None


def parse_json(text: str) -> dict | None:
    """Tolerate code fences or chatter around the JSON object."""
    match = re.search(r"\{.*\}", text or "", re.S)
    if not match:
        return None
    try:
        value = json.loads(match[0])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


async def complete_json(system: str, user: str, settings: Settings, *, prefer: str | None = None) -> Reply:
    semaphore = _semaphores.setdefault(asyncio.get_running_loop(), asyncio.Semaphore(settings.llm_concurrency))
    problems = []
    for position, (name, base_url, key, model) in enumerate(providers(settings, prefer=prefer)):
        timeout = settings.groq_timeout if name == "groq" else settings.llm_timeout
        if name == "ollama" and (problem := await ollama_problem(settings)):
            problems.append(f"ollama: {problem}")  # do not send log lines to a model that cannot answer
            continue
        try:
            async with semaphore:
                report(f"Waiting for {model}")
                if name == "cursor":
                    from app.llm import cursor_client  # imported lazily: optional provider

                    text = await asyncio.wait_for(cursor_client.complete(system, user, settings), timeout)
                else:
                    async with AsyncOpenAI(api_key=key, base_url=base_url, timeout=timeout,
                                           max_retries=0) as llm:
                        extra = {}
                        if name == "groq":  # keep the reasoning short so the JSON answer comes back quickly
                            extra = {"max_tokens": 800, "extra_body": {"reasoning_effort": "low"}}
                        response = await llm.chat.completions.create(
                            model=model, temperature=0.2,
                            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                            **extra,
                        )
                    text = response.choices[0].message.content
            data = parse_json(text)
            if data is not None:
                is_primary = position == 0 and name != "ollama"
                return Reply(data, name, not is_primary, "; ".join(problems) or None)
            problems.append(f"{name}: reply was not JSON")
        except Exception as error:  # auth, rate limit, timeout, connection refused ...
            status = getattr(error, "status_code", None)
            detail = f" ({error})" if name == "cursor" and isinstance(error, RuntimeError) else ""
            hint = "; check LLM_API_KEY and LLM_MODEL" if status in (400, 401, 403, 404) and name != "ollama" else ""
            problems.append(f"{name}: {type(error).__name__}{detail}" + (f" (HTTP {status})" if status else "") + hint)
    if problems:
        log.warning("LLM unavailable, using template answer: %s", "; ".join(problems))
    return Reply(None, error="; ".join(problems) or "no LLM configured")
