"""Text-only completions through a Cursor API key (LLM_PROVIDER_NAME=cursor).

Cursor has no chat-completions API; its supported route is the SDK, which runs an *agent*. Our prompts
contain untrusted log text, so the agent is locked down: no built-in tools, no MCP servers, no project
or user settings, an empty temporary folder, and any reply that involved a tool call is rejected.
Do not remove those restrictions. Usage is billed to the Cursor plan that owns the key.
"""
from __future__ import annotations

import tempfile

import httpx
from cursor_sdk import AgentOptions, LocalAgentOptions
from cursor_sdk.asyncio import AsyncAgent, AsyncClient

from app.config import Settings

INSTRUCTION = "You have no tools. Do not narrate or announce steps; reply with the JSON object only."
_variants: dict[tuple[str, str], list[dict]] = {}


async def model_selection(settings: Settings) -> dict:
    """Some plans only allow a model with fixed settings, so send the account's default variant."""
    key = (settings.llm_api_key, settings.llm_model)
    if key not in _variants:
        async with httpx.AsyncClient(timeout=15) as http:
            response = await http.get(settings.llm_base_url.rstrip("/") + "/v1/models",
                                      headers={"Authorization": f"Bearer {settings.llm_api_key}"})
        response.raise_for_status()
        for model in response.json().get("items", []):
            variants = model.get("variants") or [{}]
            chosen = next((v for v in variants if v.get("isDefault")), variants[0])
            _variants[(settings.llm_api_key, model["id"])] = chosen.get("params", [])
    return {"id": settings.llm_model, "params": _variants.get(key, [])}


async def complete(system: str, user: str, settings: Settings) -> str:
    """Return the reply text. Raises on any failure so the caller can fall back."""
    model = await model_selection(settings)
    with tempfile.TemporaryDirectory(prefix="logpulse-llm-", ignore_cleanup_errors=True) as empty:
        async with await AsyncClient.launch_bridge(workspace=empty) as bridge:
            options = AgentOptions(model=model, api_key=settings.llm_api_key, tools=[],
                                   local=LocalAgentOptions(cwd=empty, setting_sources=[]))
            agent = await AsyncAgent.create(options, client=bridge)
            run = await agent.send(f"{system}\n{INSTRUCTION}\n\n{user}")
            async for message in run.messages():
                if getattr(message, "type", "") == "tool_call":
                    raise RuntimeError("Cursor agent attempted a tool call; reply discarded")
            result = await run.wait()
    if result.status != "finished" or not result.result:
        raise RuntimeError((result.error_message or f"run ended with status {result.status}")[:200])
    return result.result
