"""Shape of data/artifacts/evaluation_report.json (served by GET /evaluation) and of a TTF forecast.

Source of truth. Mirrored by hand in contracts/evaluation_report.ts; a test checks the two agree.
Change both together and bump SCHEMA_VERSION.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

SCHEMA_VERSION = "1.0"

Scenario = Literal["normal", "disk_full", "machine_down", "network_disconnection"]
FaultScenario = Literal["disk_full", "machine_down", "network_disconnection"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", protected_namespaces=())


class TTFForecast(Strict):
    status: Literal["forecast", "threshold_exceeded", "no_upward_trend", "beyond_horizon", "insufficient_data"]
    ttf_seconds: float | None
    confidence: float
    method: Literal["linear", "exponential"] | None
    current_value: float | None
    threshold: float
    slope_per_second: float | None


class ClassifierSection(Strict):
    """Agent 2. All metric fields are null while status is "not_available"."""
    status: Literal["ok", "not_available"]
    note: str | None
    labels: list[Scenario]
    confusion_matrix: list[list[int]] | None  # rows = actual, columns = predicted, order of `labels`
    accuracy: float | None
    macro_precision: float | None
    macro_recall: float | None
    macro_f1: float | None
    pr_auc: float | None
    samples: int | None


class Rate(Strict):
    flagged: int
    total: int
    rate: float


class Spread(Strict):
    median: float
    p25: float
    p75: float
    min: float
    max: float


class RunResult(Strict):
    run_id: str
    scenario: Scenario
    onset_seconds: float | None      # seconds from run start; null = no serious fault line
    first_alarm_seconds: float | None
    lead_seconds: float | None       # onset - alarm; positive = warned early
    lead_lines: int | None           # log lines between alarm and onset
    outcome: Literal["early", "late", "missed", "alarm_without_onset", "quiet", "false_alarm"]


class ScenarioSummary(Strict):
    scenario: FaultScenario
    runs: int
    runs_with_onset: int
    alarmed: int
    early: int
    median_lead_minutes: float | None
    median_lead_lines: float | None


class EarlyWarningSection(Strict):
    """Agent 4."""
    source: Literal["trained_model", "baseline_threshold"]
    model_file: str | None
    in_sample: bool | None           # true = model saw some evaluated runs; null = unknown
    alarm_threshold: float
    horizon_windows: int
    lead_time_minutes: Spread | None  # over runs warned early only
    lead_time_lines: Spread | None
    runs_with_onset: int
    early: int
    late: int
    missed: int
    fpr_normal_containers: Rate       # on hadoop_test_normal
    fpr_normal_runs: Rate
    detection_rate_abnormal_runs: Rate
    window_pr_auc: float | None
    window_positive_rate: float | None  # PR-AUC of random guessing
    by_scenario: list[ScenarioSummary]
    runs: list[RunResult]


class TTFSection(Strict):
    threshold: float
    signal: str
    forecasts_before_onset: int
    windows_before_onset: int
    coverage: float
    runs_with_forecast: int
    median_abs_error_seconds: float | None
    median_actual_seconds: float | None
    baseline_median_abs_error_seconds: float | None  # always guessing the typical remaining time
    false_forecast_windows_normal: Rate


class RuntimeSection(Strict):
    """Filled by the backend (Block 2); Block 1 always writes not_available."""
    status: Literal["ok", "not_available"]
    sequential_ms: float | None
    parallel_ms: float | None
    speedup_x: float | None


class DatasetSection(Strict):
    runs: int
    normal_runs: int
    abnormal_runs: int
    containers: int
    log_lines: int
    train_containers: int
    test_normal_containers: int


class EarlyWarningPoint(Strict):
    """How the early-warning model did after seeing only part of each container's log."""
    log_seen_percent: int
    roc_auc: float
    caught_at_high: float  # share of faulty containers that differ from normal ones
    false_alarms_at_high: float  # share of normal containers


class TrainedModelSection(Strict):
    """Cross-validation figures from the model card of the models the backend loads."""
    jobs: int
    normal_jobs: int
    held_out_jobs: int  # never used for training or thresholds
    failure_type_accuracy: float  # over faulty jobs
    failure_type_accuracy_std: float
    majority_baseline: float  # always guessing the most common failure type
    job_detector_roc_auc: float
    job_detector_roc_auc_std: float
    early_warning: list[EarlyWarningPoint]


class EvaluationReport(Strict):
    schema_version: str
    generated_at: str
    is_mock: bool
    window_seconds: int
    onset_definition: str
    dataset: DatasetSection
    classifier: ClassifierSection
    early_warning: EarlyWarningSection
    ttf: TTFSection
    runtime: RuntimeSection
    caveats: list[str]
    trained_models: TrainedModelSection | None = None
