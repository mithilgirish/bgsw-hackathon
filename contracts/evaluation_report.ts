// Mirror of contracts/evaluation_schema.py (schema_version "1.0").
// Frontend: copy into frontend/types/ (or import from here). Do not edit one side alone.

export type Scenario = "normal" | "disk_full" | "machine_down" | "network_disconnection";
export type FaultScenario = Exclude<Scenario, "normal">;

/** Agent 4 time-to-failure for the Predictions table on "/". */
export interface TTFForecast {
  status: "forecast" | "threshold_exceeded" | "no_upward_trend" | "beyond_horizon" | "insufficient_data";
  ttf_seconds: number | null; // null unless status is "forecast" or "threshold_exceeded" (then 0)
  confidence: number; // 0-1 heuristic, NOT a probability
  method: "linear" | "exponential" | null;
  current_value: number | null;
  threshold: number;
  slope_per_second: number | null;
}

export interface ClassifierSection {
  status: "ok" | "not_available";
  note: string | null;
  labels: Scenario[];
  confusion_matrix: number[][] | null; // rows = actual, columns = predicted, order of `labels`
  accuracy: number | null; // all ratios are 0-1
  macro_precision: number | null;
  macro_recall: number | null;
  macro_f1: number | null;
  pr_auc: number | null;
  samples: number | null;
}

export interface Rate {
  flagged: number;
  total: number; // 0 = not measurable; show "n/a", not 0%
  rate: number;
}

export interface Spread {
  median: number;
  p25: number;
  p75: number;
  min: number;
  max: number;
}

export interface RunResult {
  run_id: string;
  scenario: Scenario;
  onset_seconds: number | null;
  first_alarm_seconds: number | null;
  lead_seconds: number | null; // positive = warned before onset
  lead_lines: number | null;
  outcome: "early" | "late" | "missed" | "alarm_without_onset" | "quiet" | "false_alarm";
}

export interface ScenarioSummary {
  scenario: FaultScenario;
  runs: number;
  runs_with_onset: number;
  alarmed: number;
  early: number;
  median_lead_minutes: number | null;
  median_lead_lines: number | null;
}

export interface EarlyWarningSection {
  source: "trained_model" | "baseline_threshold";
  model_file: string | null;
  in_sample: boolean | null;
  alarm_threshold: number;
  horizon_windows: number;
  lead_time_minutes: Spread | null;
  lead_time_lines: Spread | null;
  runs_with_onset: number;
  early: number;
  late: number;
  missed: number;
  fpr_normal_containers: Rate;
  fpr_normal_runs: Rate;
  detection_rate_abnormal_runs: Rate;
  window_pr_auc: number | null;
  window_positive_rate: number | null; // random-guess level for window_pr_auc
  by_scenario: ScenarioSummary[];
  runs: RunResult[];
}

export interface TTFSection {
  threshold: number;
  signal: string;
  forecasts_before_onset: number;
  windows_before_onset: number;
  coverage: number;
  runs_with_forecast: number;
  median_abs_error_seconds: number | null;
  median_actual_seconds: number | null;
  baseline_median_abs_error_seconds: number | null;
  false_forecast_windows_normal: Rate;
}

export interface RuntimeSection {
  status: "ok" | "not_available";
  sequential_ms: number | null;
  parallel_ms: number | null;
  speedup_x: number | null;
}

export interface DatasetSection {
  runs: number;
  normal_runs: number;
  abnormal_runs: number;
  containers: number;
  log_lines: number;
  train_containers: number;
  test_normal_containers: number;
}

/** How the early-warning model did after seeing only part of each container's log. */
export interface EarlyWarningPoint {
  log_seen_percent: number;
  roc_auc: number;
  caught_at_high: number; // share of faulty containers that differ from normal ones
  false_alarms_at_high: number; // share of normal containers
}

/** Cross-validation figures from the model card of the models the backend loads. */
export interface TrainedModelSection {
  jobs: number;
  normal_jobs: number;
  held_out_jobs: number; // never used for training or thresholds
  failure_type_accuracy: number; // over faulty jobs
  failure_type_accuracy_std: number;
  majority_baseline: number; // always guessing the most common failure type
  job_detector_roc_auc: number;
  job_detector_roc_auc_std: number;
  early_warning: EarlyWarningPoint[];
}

export interface EvaluationReport {
  schema_version: string;
  generated_at: string; // ISO 8601, UTC
  is_mock: boolean;
  window_seconds: number;
  onset_definition: string;
  dataset: DatasetSection;
  classifier: ClassifierSection;
  early_warning: EarlyWarningSection;
  ttf: TTFSection;
  runtime: RuntimeSection;
  caveats: string[];
  trained_models: TrainedModelSection | null;
}
