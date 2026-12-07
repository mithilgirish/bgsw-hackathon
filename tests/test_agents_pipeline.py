"""Parsing, graph parity, fallbacks, the classifier slot and citation checking."""
import asyncio
from dataclasses import replace
from pathlib import Path

import joblib
import numpy as np
import pytest
from sklearn.dummy import DummyClassifier

from app import orchestrator
from app.agents import advisor
from app.llm import client
from app.ml import classifier, features
from app.utils import parsers, scenarios
from conftest import FAULTY, HEALTHY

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


def test_dropped_in_classifier_is_used(settings):
    x = np.zeros((4, len(features.FEATURES)))
    model = DummyClassifier(strategy="constant", constant="disk_full").fit(x, ["normal", "disk_full"] * 2)
    joblib.dump({"model": model, "feature_mode": "window"}, settings.models_dir / "my_final_model.joblib")
    result, _ = run(settings)
    assert result["classifier"]["status"] == "ok"
    assert result["classifier"]["predicted_label"] == "disk_full"


def test_silent_early_warning_model_does_not_hide_faults(settings):
    x = np.zeros((4, len(features.FEATURES)))
    model = DummyClassifier(strategy="constant", constant=0).fit(x, [0, 1] * 2)  # never warns
    joblib.dump({"model": model, "feature_names": features.FEATURES, "threshold": 0.5},
                settings.models_dir / "agent4_early_warning.joblib")
    result, _ = run(settings)
    assert result["predictions"][0]["risk_level"] == "High"
    assert result["predictions"][0]["score_kind"] == "heuristic"


def test_broken_classifier_is_reported_not_fatal(settings):
    (settings.models_dir / "agent2_classifier.joblib").write_bytes(b"not a model")
    result, _ = run(settings)
    assert result["classifier"]["status"] == "error" and result["predictions"]


def test_unknown_application_is_rejected(settings):
    with pytest.raises(ValueError):
        scenarios.files_for(settings.data_dir, "disk_full", "../../etc")


@pytest.mark.skipif(not (REAL / "raw" / "Hadoop").exists(), reason="dataset not downloaded")
@pytest.mark.parametrize("split,include_traces", [
    ("hadoop_test_abnormal", True), ("hadoop_test_normal", True), ("hadoop_test_abnormal_disk_full", False)])
def test_classifier_ids_reproduce_the_dataset_files(split, include_traces):
    """The classifier's event-id features must match the published sequences."""
    lines = (REAL / "hadoop_loghub" / split).read_text().splitlines()[::12]
    for line in lines:
        key, expected = line.split(",", 1)
        app, container = key.split("/")
        events = parsers.parse_files([REAL / "raw" / "Hadoop" / app / f"{container}.log"])
        # parse_files orders by time, which is also file order within one container
        ids = classifier.container_sequences(events, REAL / "hadoop_loghub" / "Hadoop_templates.csv", include_traces)
        assert ids[container] == [int(v) for v in expected.split()], key
