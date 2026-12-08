// GENERATED from contracts/schemas.py by scripts/export_contracts.py. Do not edit by hand.

export interface AdvisorSummary {
  text: string;
  provider_used: string;
  fallback_used: boolean;
}

export interface AgentTiming {
  agent: "ingestion" | "anomaly" | "correlation" | "metrics" | "prediction" | "advisor";
  duration_ms: number;
  status: "completed" | "failed";
}

export interface Anomaly {
  id: string;
  window_start: string;
  window_end: string;
  container_id: string;
  node: string;
  kind: "silent_task" | "fault_signature" | "sequence_anomaly" | "problem_burst" | "model_outlier" | "normal_spike";
  is_anomaly: boolean;
  severity: "High" | "Medium" | "Low";
  score: number;
  detectors: string[];
  evidence: string[];
}

export interface ChatRequest {
  run_id: string;
  message: string;
  history: ChatTurn[];
}

export interface ChatResponse {
  answer: string;
  citations: Citation[];
  provider_used: string;
  fallback_used: boolean;
  latency_ms: number;
}

export interface ChatTurn {
  role: "user" | "assistant";
  content: string;
}

export interface Citation {
  event_id: string;
  timestamp: string;
  level: string;
  raw_line: string;
}

export interface ClassifierResult {
  status: "ok" | "not_available" | "error";
  model_file: string | null;
  predicted_label: string | null;
  probabilities: Record<string, number>;
  container_votes: Record<string, number>;
  note: string | null;
}

export interface ComponentCount {
  name: string;
  count: number;
  problems: number;
}

export interface ContainerAnalysis {
  container_id: string;
  node: string;
  sequence_length: number;
  deeplog_unexpected: number;
  deeplog_flagged: boolean;
  detector_flags: Record<string, boolean>;
  detector_votes: number;
  failure_probability: number;
  risk_level: "High" | "Medium" | "Low";
  failure_type: string | null;
  early_warning_at: string | null;
  early_warning_probability: number;
  unexpected: UnexpectedEvent[];
  never_seen_in_normal: NovelEvent[];
  reasons: ModelReason[];
}

export interface DecisionRequest {
  run_id: string;
  decision: "approved" | "dismissed";
}

export interface DecisionResponse {
  recommendation_id: string;
  decision: "approved" | "dismissed";
  note: string;
}

export interface DeepLogSummary {
  history: number;
  top_g: number;
  alarm_above: number;
  containers: number;
  containers_flagged: number;
}

export interface EvidenceGraph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  root_cause_node: string | null;
}

export interface GraphEdge {
  source: string;
  target: string;
  relation: string;
  weight: number;
  dependency: boolean;
}

export interface GraphNode {
  id: string;
  label: string;
  type: "fault" | "problem";
  signal: string;
  node: string;
  service: string;
  severity: "High" | "Medium" | "Low";
  count: number;
  first_seen: string;
  event_ids: string[];
}

export interface Health {
  status: "ok" | "degraded";
  data_available: boolean;
  models_loaded: Record<string, string>;
  llm_provider: string;
  llm_configured: boolean;
  ollama_available: boolean;
}

export interface HealthRow {
  name: string;
  events: number;
  warns: number;
  errors: number;
  risk_level: "High" | "Medium" | "Low";
}

export interface JobVerdict {
  risk_level: "High" | "Medium" | "Low";
  failure_probability: number;
  alarm_threshold: number;
  failure_type: string | null;
  failure_type_probabilities: Record<string, number>;
}

export interface LiveAlert {
  id: string;
  application_id: string;
  raised_at: string;
  triggers: LiveTrigger[];
  run_id: string;
  state: "analysing" | "completed" | "failed";
  health: "healthy" | "degraded" | "critical" | "unknown" | null;
  failure_type: string | null;
  node: string | null;
}

export interface LiveApplication {
  application_id: string;
  containers: number;
  lines: number;
  first_log_time: string | null;
  last_log_time: string | null;
  last_received: string;
  alerts: number;
}

export interface LiveDetectionRequest {
  enabled: boolean;
}

export interface LiveIngestRequest {
  application_id: string;
  container_id: string;
  first_line: number;
  lines: string[];
}

export interface LiveIngestResponse {
  received: number;
  next_line: number;
}

export interface LiveStatus {
  enabled: boolean;
  detecting: boolean;
  listening: string | null;
  check_seconds: number;
  applications: LiveApplication[];
  alerts: LiveAlert[];
}

export interface LiveTrigger {
  kind: "fault_signature" | "silent_task" | "problem_burst";
  detail: string;
  node: string;
  container_id: string;
  log_time: string;
  event_line: string;
}

export interface LogLine {
  event_id: string;
  timestamp: string;
  level: string;
  component: string;
  node: string;
  container_id: string;
  raw_line: string;
  stack_trace: string;
}

export interface MetricPoint {
  timestamp: string;
  total: number;
  info: number;
  warn: number;
  error: number;
  fatal: number;
  anomalous: boolean;
}

export interface MetricsSeries {
  window_seconds: number;
  points: MetricPoint[];
  top_components: ComponentCount[];
  node_health: HealthRow[];
  service_health: HealthRow[];
}

export interface ModelAnalysis {
  app_id: string;
  job: JobVerdict;
  deeplog: DeepLogSummary;
  containers: ContainerAnalysis[];
}

export interface ModelReason {
  feature: string;
  value: number;
  contribution: number;
  meaning: string;
  event_id: string | null;
}

export interface NovelEvent {
  event_id: string;
  template_id: number;
  template: string;
  count: number;
}

export interface Prediction {
  id: string;
  target_type: "node" | "service";
  target: string;
  failure_type: string;
  risk_level: "High" | "Medium" | "Low";
  risk_score: number;
  score_kind: "model" | "calibrated" | "heuristic";
  ttf_seconds: number | null;
  ttf_status: string;
  ttf_confidence: number;
  first_warning_at: string | null;
  onset_at: string | null;
  lead_seconds: number | null;
  evidence: string[];
  warning_source: "silent_task" | "model" | "baseline" | null;
  warning_evidence: string[];
}

export interface Recommendation {
  id: string;
  rank: number;
  title: string;
  action: string;
  why: string;
  expected_impact: string;
  est_recovery: string;
  confidence: number;
  evidence: string[];
  decision: "pending" | "approved" | "dismissed";
}

export interface ResultPayload {
  run_id: string;
  scenario_id: "disk_full" | "machine_down" | "network_disconnection" | "normal" | "live";
  application_id: string;
  execution_mode: "parallel" | "sequential" | "benchmark";
  created_at: string;
  summary: Summary;
  timings: Timings;
  metrics_series: MetricsSeries;
  anomalies: Anomaly[];
  classifier: ClassifierResult;
  model_analysis: ModelAnalysis | null;
  evidence_graph: EvidenceGraph;
  timeline: TimelineEntry[];
  root_cause: RootCause;
  predictions: Prediction[];
  recommendations: Recommendation[];
  advisor_summary: AdvisorSummary;
  evidence_events: Record<string, LogLine>;
  errors: string[];
}

export interface RootCause {
  failure_type: string;
  confidence: number;
  suspect_node: string | null;
  graph_node_id: string | null;
  explanation: string;
  evidence: string[];
}

export interface RunRequest {
  scenario_id: "disk_full" | "machine_down" | "network_disconnection" | "normal" | "live";
  application_id: string | null;
  execution_mode: "parallel" | "sequential" | "benchmark";
  use_cache: boolean;
}

export interface RunResponse {
  run_id: string;
  state: "running" | "completed" | "failed";
  cached: boolean;
}

export interface Scenario {
  id: "disk_full" | "machine_down" | "network_disconnection" | "normal" | "live";
  label: string;
  default_application_id: string;
  application_ids: string[];
}

export interface StatusEvent {
  agent: "ingestion" | "anomaly" | "correlation" | "metrics" | "prediction" | "advisor";
  state: "queued" | "running" | "completed" | "failed";
  duration_ms: number | null;
  message: string | null;
  at: string;
  step: string | null;
  done: number | null;
  total: number | null;
  facts: Record<string, number | string>;
}

export interface StatusResponse {
  run_id: string;
  state: "running" | "completed" | "failed";
  events: StatusEvent[];
}

export interface Summary {
  health: "healthy" | "degraded" | "critical" | "unknown";
  total_events: number;
  error_count: number;
  warn_count: number;
  anomaly_count: number;
  containers: number;
  nodes: string[];
  services: string[];
  time_start: string | null;
  time_end: string | null;
  highest_risk_service: string | null;
  highest_risk_node: string | null;
  predicted_failure_type: string;
}

export interface TimelineEntry {
  timestamp: string;
  node: string;
  service: string;
  signal: string;
  count: number;
  event_id: string;
  message: string;
}

export interface Timings {
  agents: AgentTiming[];
  wall_ms: number;
  sequential_ms: number | null;
  parallel_ms: number | null;
  speedup_x: number | null;
}

export interface UnexpectedEvent {
  event_id: string;
  template_id: number;
  template: string;
  expected: string[];
}
