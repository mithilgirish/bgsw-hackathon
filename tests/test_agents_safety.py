"""What must hold when things go wrong: failed steps, bad LLM replies, hindsight and concurrent writes."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import httpx
import pandas as pd
import pytest
from conftest import FAULTY
from fastapi.testclient import TestClient
from test_api_endpoints import wait

from app import orchestrator
from app.agents import advisor
from app.llm import client
from app.main import create_app
from app.utils import parsers


def run(settings, scenario="disk_full"):
    result, _ = asyncio.run(orchestrator.run_pipeline("a" * 32, scenario, None, "parallel", False, settings, lambda e: None))
    return result


def boom(*args):
    raise RuntimeError("boom")


def reply_with(monkeypatch, data, calls=None):
    async def fake(system, user, settings):
        if calls is not None:
            calls.append(user)
        return client.Reply(data, "grok", False)

    monkeypatch.setattr(client, "complete_json", fake)


def test_failed_prediction_is_not_reported_as_healthy(settings, monkeypatch):
    monkeypatch.setattr("app.agents.prediction.run", boom)
    result = run(settings)
    assert result["summary"]["health"] == "unknown"
    assert "looks healthy" not in result["advisor_summary"]["text"]
    assert [r["title"] for r in result["recommendations"]] == ["Re-run the analysis"]


@pytest.mark.parametrize("data", [
    {"summary": "s", "recommendations": None},
    {"summary": "s", "recommendations": [{"id": "R1", "cited_event_ids": None}]},
    {"summary": "s", "recommendations": [{"id": ["R1"]}, "x", {"id": "R1", "cited_event_ids": [{}]}]},
])
def test_malformed_llm_reply_keeps_the_recommendations(settings, monkeypatch, data):
    reply_with(monkeypatch, data)
    result = run(settings)
    assert result["recommendations"] and result["advisor_summary"]["provider_used"] == "grok"
    events = parsers.parse_files(sorted((settings.data_dir / "raw" / "Hadoop" / FAULTY).glob("*.log")))
    reply_with(monkeypatch, {"answer": "ok", "cited_event_ids": None})
    assert asyncio.run(advisor.chat("why?", [], result, events, settings))["citations"] == []


@pytest.mark.parametrize("failure", ["slow", "crash"])
def test_llm_that_hangs_or_crashes_falls_back_to_the_template(settings, monkeypatch, failure):
    async def fake(system, user, settings):
        if failure == "crash":
            raise KeyError("choices")
        await asyncio.sleep(5)

    monkeypatch.setattr(client, "complete_json", fake)
    result = run(replace(settings, llm_budget=0.2))
    assert len(result["recommendations"]) == 3 and result["advisor_summary"]["provider_used"] == "template"
    assert result["advisor_summary"]["fallback_used"]


def test_invented_ids_are_removed_from_the_summary_and_label_is_not_sent(settings, monkeypatch):
    calls = []
    reply_with(monkeypatch, {"summary": "Disk full, see E999999.", "recommendations": []}, calls)
    assert "E999999" not in run(settings)["advisor_summary"]["text"]
    assert "scenario_selected_by_user" not in calls[0]


def test_healthy_run_never_calls_the_llm(settings, monkeypatch):
    calls = []
    reply_with(monkeypatch, {"summary": "s"}, calls)
    result = run(settings, "normal")
    assert result["summary"]["health"] == "healthy" and not calls and not result["advisor_summary"]["fallback_used"]


def test_llm_modes_limit_where_logs_can_go(settings):
    both = replace(settings, llm_api_key="k", ollama_base_url="http://localhost:11434/v1")
    assert [p[0] for p in client.providers(replace(both, llm_mode="local_only"))] == ["ollama"]
    assert client.providers(replace(both, llm_mode="template_only")) == []
    assert len(client.providers(both)) == 2
    with_groq = replace(both, groq_api_key="g")
    assert [p[0] for p in client.providers(with_groq)] == [with_groq.llm_provider_name, "groq", "ollama"]
    assert [p[0] for p in client.providers(with_groq, prefer="groq")] == ["groq", with_groq.llm_provider_name, "ollama"]
    assert [p[0] for p in client.providers(replace(with_groq, llm_mode="local_only"), prefer="groq")] == ["ollama"]


def test_warning_evidence_never_comes_from_the_future(settings):
    result = run(settings)
    warned = [p for p in result["predictions"] if p["first_warning_at"]]
    assert warned
    for prediction in warned:
        assert prediction["warning_source"] and prediction["warning_evidence"]
        moment = pd.Timestamp(prediction["first_warning_at"])
        for event_id in prediction["warning_evidence"]:
            assert pd.Timestamp(result["evidence_events"][event_id]["timestamp"]) <= moment


def test_simultaneous_approvals_are_all_kept(data_dir):
    with TestClient(create_app()) as api:
        run_id = api.post("/api/run", json={"scenario_id": "disk_full"}).json()["run_id"]
        wait(api, run_id)

        def approve(number):
            body = {"run_id": run_id, "decision": "approved"}
            return api.post(f"/api/recommendations/R{number % 3 + 1}/decision", json=body).status_code

        with ThreadPoolExecutor(12) as pool:
            assert set(pool.map(approve, range(120))) == {200}
        decisions = [r["decision"] for r in api.get(f"/api/results/{run_id}").json()["recommendations"]]
        assert decisions == ["approved"] * 3


def test_a_missing_ollama_model_is_reported_and_never_called(settings, monkeypatch):
    class Http:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return None
        async def get(self, url):
            return httpx.Response(200, json={"data": [{"id": "other:7b"}]}, request=httpx.Request("GET", url))

    monkeypatch.setattr(client.httpx, "AsyncClient", Http)
    monkeypatch.setattr(client, "AsyncOpenAI", boom)  # would fail loudly if the model were called
    local = replace(settings, ollama_base_url="http://localhost:11434/v1", ollama_model="wanted:7b")
    reply = asyncio.run(client.complete_json("system", "user", local))
    assert reply.data is None and "'wanted:7b' is not installed" in reply.error
    assert not asyncio.run(client.ollama_available(local))
    assert asyncio.run(client.ollama_available(replace(local, ollama_model="other:7b")))


@pytest.mark.parametrize("question,asked", [
    ("What is wrong with my logs?", "overview"), ("Which node is most at risk?", "risk"),
    ("What should I do next?", "actions"), ("When will it fail?", "timing"), ("How long until it fails?", "timing"),
    ("How long will recovery take?", "recovery"), ("Why do you think the disk is full?", "why"),
    ("Show lines about the disk", "search"), ("Tell me a joke", "other"),
])
def test_template_chat_understands_the_question(question, asked):
    assert advisor.intent(question.lower()) == asked


def test_template_chat_answers_each_question_differently(settings):
    result = run(settings)
    questions = ("What is wrong?", "Which node is most at risk?", "What should I do next?", "When will it fail?",
                 "How long will recovery take?", "Why?", "Tell me a joke")
    answers = {q: advisor.template_chat(q, result, [])[0] for q in questions}
    assert len(set(answers.values())) == len(questions)
    assert answers["Tell me a joke"].startswith("The definite finding is this.")
    assert "no CPU" not in advisor.template_chat("Why is CPU high?", result, [])[0]
    assert "disk" in advisor.template_chat("Why is CPU high?", result, [])[0].lower()
    healthy = run(settings, "normal")
    assert "nothing to fix" in advisor.template_chat("What should I do next?", healthy, [])[0]
