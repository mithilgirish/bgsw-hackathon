"""Shared LangGraph state. Each parallel agent writes only its own key; lists use append reducers."""
from __future__ import annotations

import operator
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field


class PipelineState(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    scenario_id: str
    application_id: str
    files: list[str]
    processed_file: str

    events: Any = None                     # Agent 1 (pandas DataFrame)
    ingestion: dict | None = None          # Agent 1
    anomalies: dict | None = None          # Agent 2
    correlation: dict | None = None        # Agent 3
    metrics: dict | None = None            # stats worker
    predictions: dict | None = None        # Agent 4
    advice: dict | None = None             # Agent 5

    timings: Annotated[list[dict], operator.add] = Field(default_factory=list)
    errors: Annotated[list[str], operator.add] = Field(default_factory=list)
