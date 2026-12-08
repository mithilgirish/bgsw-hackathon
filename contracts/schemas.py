"""API contract (Pydantic v2). `python -m scripts.export_contracts` mirrors it into contracts/api.ts."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field

Level = Literal["High", "Medium", "Low"]
# "live": logs a Hadoop node sent (data/live); application_id is then required.
ScenarioId = Literal["disk_full", "machine_down", "network_disconnection", "normal", "live"]
ExecutionMode = Literal["parallel", "sequential", "benchmark"]
AgentName = Literal["ingestion", "anomaly", "correlation", "metrics", "prediction", "advisor"]


class Scenario(BaseModel):
    id: ScenarioId
    label: str
    default_application_id: str
    application_ids: list[str]


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    data_available: bool
    models_loaded: dict[str, str]  # "deeplog_suite" -> "ready", "not found" or "error: ..."
    llm_provider: str
    llm_configured: bool
    ollama_available: bool


LiveLine = Annotated[str, Field(max_length=32_768)]


class LiveIngestRequest(BaseModel):
    """New lines of one container log, sent by a Hadoop node (infra/hadoop/sender). Line numbers start at 0."""
    application_id: str = Field(pattern=r"^application_\d+_\d+$")
    container_id: str = Field(pattern=r"^container_(e\d+_)?\d+_\d+_\d+_\d+$")
    first_line: int = Field(ge=0)  # line number of lines[0] in the node's file
    lines: list[LiveLine] = Field(max_length=500)


class LiveIngestResponse(BaseModel):
    # The whole batch is confirmed, even lines that were already stored (a resend after a lost answer is
    # stored once): received == len(lines) and next_line == first_line + len(lines).
    received: int
    next_line: int


class LiveTrigger(BaseModel):
    """What the 30-second check saw in a live job. Rules only, no model: it decides whether to run the agents."""
    kind: Literal["fault_signature", "silent_task", "problem_burst"]
    detail: str          # e.g. "disk full on MSRA-SA-39"
    node: str
    container_id: str
    log_time: str        # timestamp of the line that set it off, as logged
    event_line: str      # that line, as text


class LiveAlert(BaseModel):
    id: str
    application_id: str
    raised_at: str       # wall clock, UTC
    triggers: list[LiveTrigger]
    run_id: str          # the full analysis it started
    state: Literal["analysing", "completed", "failed"]
    health: Literal["healthy", "degraded", "critical", "unknown"] | None = None  # filled when completed
    failure_type: str | None = None
    node: str | None = None


class LiveApplication(BaseModel):
    application_id: str
    containers: int
    lines: int
    first_log_time: str | None
    last_log_time: str | None
    last_received: str   # wall clock, UTC
    alerts: int


class LiveStatus(BaseModel):
    enabled: bool        # LIVE_LISTEN and LIVE_TOKEN are set
    detecting: bool      # the 30 s check runs; when off, logs are still received and checked once it is back on
    listening: str | None
    check_seconds: int
    applications: list[LiveApplication]
    alerts: list[LiveAlert]  # newest first


class LiveDetectionRequest(BaseModel):
    enabled: bool


class RunRequest(BaseModel):
    scenario_id: ScenarioId
    application_id: str | None = None
    execution_mode: ExecutionMode = "parallel"
    use_cache: bool = True


class RunResponse(BaseModel):
    run_id: str
    state: Literal["running", "completed", "failed"]
    cached: bool


class StatusEvent(BaseModel):
    agent: AgentName
    state: Literal["queued", "running", "completed", "failed"]
    duration_ms: float | None = None
    message: str | None = None
    at: str
    step: str | None = None  # what the agent is doing right now
    done: int | None = None  # progress through that step
    total: int | None = None
    facts: dict[str, int | str] = Field(default_factory=dict)  # values measured so far in this run


class StatusResponse(BaseModel):
    run_id: str
    state: Literal["running", "completed", "failed"]
    events: list[StatusEvent]


class LogLine(BaseModel):
    event_id: str
    timestamp: str
    level: str
    component: str
    node: str
    container_id: str
    raw_line: str
    stack_trace: str


class Summary(BaseModel):
    health: Literal["healthy", "degraded", "critical", "unknown"]  # unknown = a step failed
    total_events: int
    error_count: int
    warn_count: int
    anomaly_count: int
    containers: int
    nodes: list[str]
    services: list[str]
    time_start: str | None
    time_end: str | None
    highest_risk_service: str | None
    highest_risk_node: str | None
    predicted_failure_type: str


class AgentTiming(BaseModel):
    agent: AgentName
    duration_ms: float
    status: Literal["completed", "failed"]


class Timings(BaseModel):
    agents: list[AgentTiming]
    wall_ms: float
    sequential_ms: float | None  # measured sequential run on the same input, Advisor step excluded
    parallel_ms: float | None    # measured parallel run, Advisor step excluded
    speedup_x: float | None      # sequential_ms / parallel_ms, only when both were measured


class MetricPoint(BaseModel):
    timestamp: str
    total: int
    info: int
    warn: int
    error: int
    fatal: int
    anomalous: bool


class ComponentCount(BaseModel):
    name: str
    count: int
    problems: int


class HealthRow(BaseModel):
    name: str
    events: int
    warns: int
    errors: int
    risk_level: Level


class MetricsSeries(BaseModel):
    window_seconds: int
    points: list[MetricPoint]
    top_components: list[ComponentCount]
    node_health: list[HealthRow]
    service_health: list[HealthRow]


class Anomaly(BaseModel):
    id: str
    window_start: str
    window_end: str
    container_id: str
    node: str
    kind: Literal["silent_task", "fault_signature", "sequence_anomaly", "problem_burst", "model_outlier",
                  "normal_spike"]
    is_anomaly: bool  # false = a spike judged to be normal fluctuation
    severity: Level
    score: float
    detectors: list[str]
    evidence: list[str]  # event_ids


class ClassifierResult(BaseModel):
    status: Literal["ok", "not_available", "error"]
    model_file: str | None
    predicted_label: str | None
    probabilities: dict[str, float]
    container_votes: dict[str, int]
    note: str | None


class JobVerdict(BaseModel):
    risk_level: Level
    failure_probability: float
    alarm_threshold: float
    failure_type: str | None
    failure_type_probabilities: dict[str, float]


class DeepLogSummary(BaseModel):
    history: int            # events DeepLog looks back at
    top_g: int              # an event outside its top g guesses is "unexpected"
    alarm_above: float      # unexpected events a container may have before it is flagged
    containers: int
    containers_flagged: int


class UnexpectedEvent(BaseModel):
    event_id: str
    template_id: int
    template: str
    expected: list[str]


class NovelEvent(BaseModel):
    event_id: str
    template_id: int
    template: str
    count: int


class ModelReason(BaseModel):
    feature: str
    value: float
    contribution: float
    meaning: str
    event_id: str | None


class ContainerAnalysis(BaseModel):
    container_id: str
    node: str
    sequence_length: int
    deeplog_unexpected: int
    deeplog_flagged: bool
    detector_flags: dict[str, bool]
    detector_votes: int
    failure_probability: float
    risk_level: Level
    failure_type: str | None
    early_warning_at: str | None
    early_warning_probability: float
    unexpected: list[UnexpectedEvent]
    never_seen_in_normal: list[NovelEvent]
    reasons: list[ModelReason]


class ModelAnalysis(BaseModel):
    """Output of the trained suite: why the models decided what they did."""
    app_id: str
    job: JobVerdict
    deeplog: DeepLogSummary
    containers: list[ContainerAnalysis]  # DeepLog-flagged first, then by failure probability


class GraphNode(BaseModel):
    id: str
    label: str
    type: Literal["fault", "problem"]
    signal: str
    node: str
    service: str
    severity: Level
    count: int
    first_seen: str
    event_ids: list[str]


class GraphEdge(BaseModel):
    source: str
    target: str
    relation: str  # "same_container" | "same_node" | "references_node" | "follows"
    weight: float
    dependency: bool = False  # the effect's service depends on the cause's (contracts/service_topology.json)


class EvidenceGraph(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    root_cause_node: str | None


class TimelineEntry(BaseModel):
    timestamp: str
    node: str
    service: str
    signal: str
    count: int
    event_id: str
    message: str


class RootCause(BaseModel):
    failure_type: str
    confidence: float  # share of weighted signature evidence, not a probability
    suspect_node: str | None
    graph_node_id: str | None
    explanation: str
    evidence: list[str]


class Prediction(BaseModel):
    id: str
    target_type: Literal["node", "service"]
    target: str
    failure_type: str
    risk_level: Level
    risk_score: float
    score_kind: Literal["model", "calibrated", "heuristic"]  # "model" = trained LightGBM probability
    ttf_seconds: float | None
    ttf_status: str
    ttf_confidence: float
    first_warning_at: str | None
    onset_at: str | None
    lead_seconds: float | None
    evidence: list[str]  # from the complete log, like failure_type and risk_level
    warning_source: Literal["silent_task", "model", "baseline"] | None = None
    warning_evidence: list[str] = Field(default_factory=list)  # only lines logged by first_warning_at


class Recommendation(BaseModel):
    id: str
    rank: int
    title: str
    action: str
    why: str
    expected_impact: str
    est_recovery: str
    confidence: float
    evidence: list[str]
    decision: Literal["pending", "approved", "dismissed"] = "pending"


class AdvisorSummary(BaseModel):
    text: str
    provider_used: str
    fallback_used: bool


class ResultPayload(BaseModel):
    run_id: str
    scenario_id: ScenarioId
    application_id: str
    execution_mode: ExecutionMode
    created_at: str
    summary: Summary
    timings: Timings
    metrics_series: MetricsSeries
    anomalies: list[Anomaly]
    classifier: ClassifierResult
    model_analysis: ModelAnalysis | None = None  # null when no trained suite is installed
    evidence_graph: EvidenceGraph
    timeline: list[TimelineEntry]
    root_cause: RootCause
    predictions: list[Prediction]
    recommendations: list[Recommendation]
    advisor_summary: AdvisorSummary
    evidence_events: dict[str, LogLine]  # every event_id referenced above
    errors: list[str]


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class ChatRequest(BaseModel):
    run_id: str
    message: str = Field(min_length=1, max_length=2000)
    history: list[ChatTurn] = Field(default_factory=list, max_length=20)


class Citation(BaseModel):
    event_id: str
    timestamp: str
    level: str
    raw_line: str


class ChatResponse(BaseModel):
    answer: str
    citations: list[Citation]
    provider_used: str
    fallback_used: bool
    latency_ms: float


class DecisionRequest(BaseModel):
    run_id: str
    decision: Literal["approved", "dismissed"]


class DecisionResponse(BaseModel):
    recommendation_id: str
    decision: Literal["approved", "dismissed"]
    note: str
