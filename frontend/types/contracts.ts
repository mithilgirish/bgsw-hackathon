// Mirror of contracts/schemas.py. Change both together.

export type ScenarioId = "normal" | "disk_full" | "machine_down" | "network_disconnection";
export type FailureType = "disk_full" | "machine_down" | "network_disconnection" | "unknown";
export type ExecutionMode = "parallel" | "sequential";
export type Risk = "High" | "Medium" | "Low";
export type TtfKind = "timeout_countdown" | "trend_extrapolation" | "none";
export type MetricSource = "direct" | "log_derived" | "unavailable";
export type AgentState =
  | "queued" | "running" | "done" | "skipped" | "fallback" | "rejected" | "failed";
export type EventCategory =
  | "error" | "warning" | "restart" | "failure" | "timeout" | "slow" | "retry";
export type AnomalyKind = "silent_task" | "error_spike" | "new_error_pattern" | "fatal";

export interface Citation {
  event_id: string;
  timestamp: string;
  level: string;
  raw_line: string;
}

export interface TimeRange {
  start: string;
  end: string;
}

export interface NameCount {
  name: string;
  count: number;
}

export interface Scenario {
  id: ScenarioId;
  label: string;
  description: string;
  application_id: string;
  job_type: string;
  time_range: TimeRange | null;
  onset_at: string | null;
}

export interface RunRequest {
  scenario_id: ScenarioId;
  execution_mode?: ExecutionMode;
  as_of?: string | null;
  force?: boolean;
}

export interface RunResponse {
  run_id: string;
  cached: boolean;
}

export interface StatusEvent {
  run_id: string;
  agent: string;
  state: AgentState;
  duration_ms: number | null;
  message: string;
  timestamp: string;
}

export interface AgentReport {
  agent: string;
  status: AgentState;
  decision: string;
  confidence: number | null;
  evidence_ids: string[];
  tools_used: string[];
  duration_ms: number;
  fallback_used: boolean;
  handoff_note: string;
}

export interface RunSummary {
  run_id: string;
  scenario_id: ScenarioId;
  application_id: string;
  execution_mode: ExecutionMode;
  as_of: string | null;
  highest_risk: Risk;
  headline: string;
}

export interface DatasetProfile {
  application_id: string;
  job_type: string;
  log_format: string;
  containers: number;
  lines: number;
  events: number;
  continuation_lines: number;
  time_range: TimeRange;
  duration_s: number;
  components: NameCount[];
  levels: Record<string, number>;
}

export interface MetricPoint {
  t: string;
  value: number;
}

export interface MetricSeries {
  name: string;
  unit: string;
  source: MetricSource;
  points: MetricPoint[];
}

export interface TimelineEvent {
  event_id: string;
  timestamp: string;
  level: string;
  component: string;
  container_id: string;
  categories: EventCategory[];
  message: string;
}

export interface Anomaly {
  id: string;
  kind: AnomalyKind;
  component: string;
  window_start: string;
  window_end: string;
  observed: number;
  baseline: number | null;
  severity: Risk;
  description: string;
  event_ids: string[];
  citations: Citation[];
}

export interface Findings {
  key_patterns: string[];
  top_anomalies: string[];
  affected_components: string[];
  early_signals: string[];
}

export interface Compression {
  raw_lines: number;
  significant_events: number;
  incidents: number;
  actions: number;
}

export interface Timings {
  per_agent: Record<string, number>;
  sequential_ms: number | null;
  parallel_ms: number | null;
  speedup_x: number | null;
}

export interface Incident {
  id: string;
  title: string;
  component: string;
  window_start: string;
  window_end: string;
  risk: Risk;
  anomaly_ids: string[];
}

export interface GraphNode {
  id: string;
  label: string;
  kind: string;
  anomaly_score: number | null;
  first_seen: string | null;
  event_ids: string[];
}

export interface GraphEdge {
  source: string;
  target: string;
  relation: string;
  confidence: number;
  evidence_event_ids: string[];
}

export interface EvidenceGraph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  root_cause_node: string | null;
}

export interface Prediction {
  id: string;
  target: string;
  failure_type: FailureType;
  probability: number | null;
  risk: Risk;
  ttf_seconds: number | null;
  ttf_low: number | null;
  ttf_high: number | null;
  ttf_kind: TtfKind;
  ttf_reason: string;
  explanation: string;
  citations: Citation[];
}

export interface Hypothesis {
  cause: string;
  supporting_event_ids: string[];
  contradicting_event_ids: string[];
  confidence: number;
}

export interface VerificationCheck {
  name: string;
  passed: boolean;
  detail: string;
}

export interface Verification {
  verdict: "verified" | "insufficient_evidence" | "not_applicable";
  checks: VerificationCheck[];
}

export interface Recommendation {
  id: string;
  prediction_id: string;
  action_id: string;
  priority: number;
  title: string;
  rationale: string;
  expected_impact: string;
  recovery_time_estimate_min: number | null;
  requires_approval: boolean;
  confidence: Risk;
  status: "proposed" | "approved" | "dismissed" | "simulated";
  citations: Citation[];
}

export interface ResultPayload {
  summary: RunSummary;
  profile: DatasetProfile;
  findings: Findings;
  compression: Compression;
  timings: Timings;
  metrics_series: MetricSeries[];
  timeline: TimelineEvent[];
  anomalies: Anomaly[];
  incidents: Incident[];
  evidence_graph: EvidenceGraph;
  predictions: Prediction[];
  hypotheses: Hypothesis[];
  verification: Verification;
  recommendations: Recommendation[];
  advisor_summary: string;
  agent_trace: AgentReport[];
  fallback_used: boolean;
}

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}

export interface ChatRequest {
  run_id: string;
  message: string;
  history: ChatMessage[];
}

export interface ChatResponse {
  answer: string;
  citations: Citation[];
  verified: boolean;
  provider_used: "grok" | "ollama" | "template";
  fallback_used: boolean;
  latency_ms: number;
}

export interface DecisionRequest {
  run_id: string;
  decision: "approved" | "dismissed";
  note?: string;
}

export interface HealthResponse {
  status: "ok" | "degraded";
  models_loaded: string[];
  stub_models: string[];
  llm_mode: "auto" | "local_only" | "template_only";
  llm_provider: "grok" | "ollama" | "template";
  ollama_available: boolean;
  use_jev: boolean;
}

export interface ErrorResponse {
  error: { code: string; message: string };
}
