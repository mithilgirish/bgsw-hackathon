"""Parsing, graph parity, fallbacks and citation checking."""
import asyncio
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import FAULTY, HEALTHY

from app import orchestrator
from app.agents import advisor
from app.llm import client
from app.utils import parsers, scenarios
from app.utils.event_ids import load_matcher

REAL = Path(__file__).resolve().parents[1] / "data"


def run(settings, scenario="disk_full", mode="parallel"):
    events = []
    result, _ = asyncio.run(orchestrator.run_pipeline("a" * 32, scenario, None, mode, False, settings, events.append))
    return result, events


def test_stack_traces_merge_and_node_is_extracted(data_dir):
    events = parsers.parse_files(sorted((data_dir / "raw" / "Hadoop" / FAULTY).glob("*.log")))
    fatal = events[events["level"] == "FATAL"].iloc[0]
    assert "not enough space" in fatal["trace"] and fatal["signal"] == "disk_full"
    assert fatal["exception_type"] == "java.io.IOException"
    assert set(events["host_node"]) == {"MSRA-SA-41"}


def test_faulty_and_healthy_runs(settings):
    faulty, statuses = run(settings)
    assert faulty["summary"]["health"] == "critical"
    assert faulty["root_cause"]["failure_type"] == "disk_full"
    assert faulty["root_cause"]["suspect_node"] == "MSRA-SA-41"
    assert faulty["predictions"][0]["lead_seconds"] > 0
    assert {e["agent"] for e in statuses if e["state"] == "completed"} == set(orchestrator.AGENTS)
    referenced = {i for r in faulty["recommendations"] for i in r["evidence"]}
    assert referenced and referenced <= set(faulty["evidence_events"])

    healthy, _ = run(settings, "normal")
    assert healthy["application_id"] == HEALTHY and healthy["summary"]["health"] == "healthy"
    assert healthy["predictions"] == []


def test_parallel_and_sequential_agree(settings):
    first, _ = run(settings, mode="parallel")
    second, _ = run(settings, mode="sequential")
    for key in ("anomalies", "root_cause", "predictions", "evidence_graph"):
        assert first[key] == second[key], key
    assert second["timings"]["speedup_x"] is not None


def test_worker_processes_give_the_same_answers(settings):
    threaded, _ = run(settings)
    try:
        processed, _ = run(replace(settings, agent_executor="process"))
    finally:
        orchestrator.shutdown()
    for key in ("anomalies", "root_cause", "predictions"):
        assert threaded[key] == processed[key], key
    assert not [e for e in processed["errors"] if not e.startswith("advisor")]


def test_llm_outage_falls_back(settings):
    broken = replace(settings, llm_api_key="not-a-key", llm_base_url="http://127.0.0.1:9/v1", llm_timeout=1)
    result, _ = run(broken)
    assert result["advisor_summary"] == {**result["advisor_summary"], "provider_used": "template", "fallback_used": True}
    assert any(e.startswith("advisor:") for e in result["errors"])
    assert not any("not-a-key" in e for e in result["errors"])


def test_invented_citations_are_removed(settings, monkeypatch):
    result, _ = run(settings)
    events = parsers.parse_files(sorted((settings.data_dir / "raw" / "Hadoop" / FAULTY).glob("*.log")))
    real = result["root_cause"]["evidence"][0]

    async def fake(system, user, settings):
        assert "<log_evidence>" in user
        return client.Reply({"answer": f"Disk is full [{real}] [E999999]", "cited_event_ids": [real, "E999999"]},
                            "grok", False)

    monkeypatch.setattr(client, "complete_json", fake)
    reply = asyncio.run(advisor.chat("why?", [], result, events, settings))
    assert [c["event_id"] for c in reply["citations"]] == [real]
    assert "E999999" not in reply["answer"] and reply["provider_used"] == "grok"


def test_agent_failure_degrades_instead_of_crashing(settings, monkeypatch):
    def boom(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr("app.agents.correlation.run", boom)
    result, statuses = run(settings)
    assert result["evidence_graph"]["nodes"] == [] and result["predictions"]
    assert any(e["agent"] == "correlation" and e["state"] == "failed" for e in statuses)


def test_unknown_application_is_rejected(settings):
    with pytest.raises(ValueError):
        scenarios.files_for(settings.data_dir, "disk_full", "../../etc")


@pytest.mark.skipif(not (scenarios.raw_dir(REAL)).exists(), reason="dataset not downloaded")
@pytest.mark.parametrize("split,include_traces", [
    ("hadoop_test_abnormal", True), ("hadoop_test_normal", True), ("hadoop_test_abnormal_disk_full", False)])
def test_event_ids_reproduce_the_dataset_files(split, include_traces):
    """Event ids rebuilt from the raw logs must match the published sequences the models trained on."""
    matcher = load_matcher(str(REAL / "hadoop_loghub" / "Hadoop_templates.csv"))
    lines = (REAL / "hadoop_loghub" / split).read_text().splitlines()[::12]
    for line in lines:
        key, expected = line.split(",", 1)
        app, container = key.split("/")
        events = parsers.parse_files([scenarios.raw_dir(REAL) / app / f"{container}.log"])
        # parse_files orders by time, which is also file order within one container
        found = (matcher.id_of_line(line) for lines in events["physical_lines"]
                 for line in (lines if include_traces else lines[:1]))
        assert [i for i in found if i is not None] == [int(v) for v in expected.split()], key
