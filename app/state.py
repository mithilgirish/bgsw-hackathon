"""LangGraph state. Each parallel branch owns one key; shared lists use reducers."""

import operator
from datetime import datetime
from typing import Annotated, TypedDict

from app.agents.anomaly import AnomalyResult
from app.agents.ingestion import Parsed
from contracts.schemas import AgentReport, MetricSeries, ResultPayload, RunRequest


class PipelineState(TypedDict, total=False):
    run_id: str
    request: RunRequest
    parsed: Parsed
    now: datetime
    anomalies: AnomalyResult
    metrics: list[MetricSeries]
    result: ResultPayload
    reports: Annotated[list[AgentReport], operator.add]
