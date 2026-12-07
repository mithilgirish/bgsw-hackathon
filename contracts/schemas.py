"""Single source of truth for API shapes. Mirror every change in frontend/types/contracts.ts."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ScenarioId = Literal["normal", "disk_full", "machine_down", "network_disconnection"]
FailureType = Literal["disk_full", "machine_down", "network_disconnection", "unknown"]
ExecutionMode = Literal["parallel", "sequential"]
Risk = Literal["High", "Medium", "Low"]
TtfKind = Literal["timeout_countdown", "trend_extrapolation", "none"]
MetricSource = Literal["direct", "log_derived", "unavailable"]
AgentState = Literal["queued", "running", "done", "skipped", "fallback", "rejected", "failed"]
EventCategory = Literal["error", "warning", "restart", "failure", "timeout", "slow", "retry"]
AnomalyKind = Literal["silent_task", "error_spike", "new_error_pattern", "fatal"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Citation(Model):
    event_id: str
    timestamp: datetime
    level: str
    raw_line: str


class TimeRange(Model):
    start: datetime
    end: datetime


class NameCount(Model):
    name: str
    count: int


class Scenario(Model):
    id: ScenarioId
    label: str
    description: str
    application_id: str
    job_type: str
    time_range: TimeRange | None = None
    onset_at: datetime | None = None


class RunRequest(Model):
    scenario_id: ScenarioId
    execution_mode: ExecutionMode = "parallel"
    as_of: datetime | None = None
    force: bool = False


class RunResponse(Model):
    run_id: str
    cached: bool


class StatusEvent(Model):
    run_id: str
    agent: str
    state: AgentState
    duration_ms: float | None = None
    message: str = ""
    timestamp: datetime


class AgentReport(Model):
    agent: str
    status: AgentState
    decision: str
    confidence: float | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    tools_used: list[str] = Field(default_factory=list)
    duration_ms: float = 0.0
    fallback_used: bool = False
    handoff_note: str = ""


class RunSummary(Model):
    run_id: str
    scenario_id: ScenarioId
    application_id: str
    execution_mode: ExecutionMode
    as_of: datetime | None
    highest_risk: Risk
    headline: str


class DatasetProfile(Model):
    application_id: str
    job_type: str
    log_format: str
    containers: int
    lines: int
    events: int
    continuation_lines: int
    time_range: TimeRange
    duration_s: float
    components: list[NameCount]
    levels: dict[str, int]


class MetricPoint(Model):
    t: datetime
    value: float


class MetricSeries(Model):
    name: str
    unit: str
    source: MetricSource
    points: list[MetricPoint]


class TimelineEvent(Model):
    event_id: str
    timestamp: datetime
    level: str
    component: str
    container_id: str
    categories: list[EventCategory]
    message: str


class Anomaly(Model):
    id: str
    kind: AnomalyKind
    component: str
    window_start: datetime
    window_end: datetime
    observed: float
    baseline: float | None
    severity: Risk
    description: str
    event_ids: list[str]
    citations: list[Citation]


class Findings(Model):
    key_patterns: list[str]
    top_anomalies: list[str]
    affected_components: list[str]
    early_signals: list[str]


class Compression(Model):
    raw_lines: int
    significant_events: int
    incidents: int
    actions: int


class Timings(Model):
    per_agent: dict[str, float]
    sequential_ms: float | None = None
    parallel_ms: float | None = None
    speedup_x: float | None = None


class Incident(Model):
    id: str
    title: str
    component: str
    window_start: datetime
    window_end: datetime
    risk: Risk
    anomaly_ids: list[str]


class GraphNode(Model):
    id: str
    label: str
    kind: str
    anomaly_score: float | None = None
    first_seen: datetime | None = None
    event_ids: list[str] = Field(default_factory=list)


class GraphEdge(Model):
    source: str
    target: str
    relation: str
    confidence: float
    evidence_event_ids: list[str]


class EvidenceGraph(Model):
    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)
    root_cause_node: str | None = None


class Prediction(Model):
    id: str
    target: str
    failure_type: FailureType
    probability: float | None
    risk: Risk
    ttf_seconds: float | None
    ttf_low: float | None = None
    ttf_high: float | None = None
    ttf_kind: TtfKind
    ttf_reason: str
    explanation: str
    citations: list[Citation]


class Hypothesis(Model):
    cause: str
    supporting_event_ids: list[str]
    contradicting_event_ids: list[str]
    confidence: float


class VerificationCheck(Model):
    name: str
    passed: bool
    detail: str


class Verification(Model):
    verdict: Literal["verified", "insufficient_evidence", "not_applicable"]
    checks: list[VerificationCheck] = Field(default_factory=list)


class Recommendation(Model):
    id: str
    prediction_id: str
    action_id: str
    priority: int
    title: str
    rationale: str
    expected_impact: str
    recovery_time_estimate_min: int | None
    requires_approval: bool
    confidence: Risk
    status: Literal["proposed", "approved", "dismissed", "simulated"] = "proposed"
    citations: list[Citation]


class ResultPayload(Model):
    summary: RunSummary
    profile: DatasetProfile
    findings: Findings
    compression: Compression
    timings: Timings
    metrics_series: list[MetricSeries]
    timeline: list[TimelineEvent]
    anomalies: list[Anomaly]
    incidents: list[Incident] = Field(default_factory=list)
    evidence_graph: EvidenceGraph = Field(default_factory=EvidenceGraph)
    predictions: list[Prediction] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    verification: Verification = Field(
        default_factory=lambda: Verification(verdict="not_applicable")
    )
    recommendations: list[Recommendation] = Field(default_factory=list)
    advisor_summary: str = ""
    agent_trace: list[AgentReport]
    fallback_used: bool = False


class ChatMessage(Model):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class ChatRequest(Model):
    run_id: str
    message: str = Field(min_length=1, max_length=2000)
    history: list[ChatMessage] = Field(default_factory=list, max_length=20)


class ChatResponse(Model):
    answer: str
    citations: list[Citation]
    verified: bool
    provider_used: Literal["grok", "ollama", "template"]
    fallback_used: bool
    latency_ms: float


class DecisionRequest(Model):
    run_id: str
    decision: Literal["approved", "dismissed"]
    note: str = Field(default="", max_length=500)


class HealthResponse(Model):
    status: Literal["ok", "degraded"]
    models_loaded: list[str]
    stub_models: list[str]
    llm_mode: Literal["auto", "local_only", "template_only"]
    llm_provider: Literal["grok", "ollama", "template"]
    ollama_available: bool
    use_jev: bool


class ErrorBody(Model):
    code: str
    message: str


class ErrorResponse(Model):
    error: ErrorBody
