"""Regenerate mock_results.json from a real disk_full run.

Day 2 sections do not exist yet, so they are hand-written and prefixed "[example]".
Usage: uv run python -m contracts.make_mock
"""

import asyncio
from pathlib import Path

from app.orchestrator import run_pipeline
from contracts.schemas import (
    EvidenceGraph,
    GraphEdge,
    GraphNode,
    Prediction,
    Recommendation,
    ResultPayload,
    RunRequest,
    Verification,
    VerificationCheck,
)

CONTRACTS = Path(__file__).parent
TARGETS = [CONTRACTS / "mock_results.json", CONTRACTS.parent / "frontend/lib/mock_results.json"]


def add_day_two_examples(result: ResultPayload) -> None:
    first, last = result.anomalies[0], result.anomalies[-1]
    cites = first.citations[:2]
    result.evidence_graph = EvidenceGraph(
        nodes=[
            GraphNode(id="cause", label="[example] Disk write failure", kind="event",
                      anomaly_score=0.9, event_ids=first.event_ids[:2]),
            GraphNode(id="effect", label="[example] Task attempts fail", kind="event",
                      anomaly_score=0.6, event_ids=last.event_ids[:2]),
        ],
        edges=[GraphEdge(source="cause", target="effect", relation="precedes", confidence=0.7,
                         evidence_event_ids=first.event_ids[:1])],
        root_cause_node="cause",
    )
    result.predictions = [Prediction(
        id="pred-1", target="ReduceTask", failure_type="disk_full", probability=0.8, risk="High",
        ttf_seconds=480, ttf_kind="timeout_countdown",
        ttf_reason="[example] Time until Hadoop declares the silent task timed out",
        explanation="[example] Tasks went silent, then disk errors followed", citations=cites,
    )]
    result.recommendations = [Recommendation(
        id="rec-1", prediction_id="pred-1", action_id="free_disk_space", priority=1,
        title="[example] Free disk space on the affected node",
        rationale="[example] Disk-space errors precede the failed attempts",
        expected_impact="Tasks can write spill and output files again",
        recovery_time_estimate_min=15, requires_approval=True, confidence="Medium",
        citations=cites,
    )]
    result.verification = Verification(
        verdict="verified",
        checks=[VerificationCheck(name="citations_exist", passed=True, detail="[example]")],
    )
    result.advisor_summary = "[example] The job is failing because a disk filled up."
    result.compression.actions = 1


async def main() -> None:
    result = await run_pipeline("mock", RunRequest(scenario_id="disk_full"))
    result.timeline = result.timeline[:60]
    for anomaly in result.anomalies:
        anomaly.citations = anomaly.citations[:3]
        for citation in anomaly.citations:
            citation.raw_line = citation.raw_line[:500]
    add_day_two_examples(result)
    text = ResultPayload.model_validate(result.model_dump()).model_dump_json(indent=2) + "\n"
    for target in TARGETS:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)


if __name__ == "__main__":
    asyncio.run(main())
