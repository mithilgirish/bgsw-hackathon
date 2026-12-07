"""Phase 1.3 tests: TTF maths, early-warning bookkeeping, and the frontend contract."""
import json
import re
from pathlib import Path

import numpy as np
import pytest

from app.ml.evaluate_all import CLASSES, classification_metrics, run_result, trained_models_section
from app.ml.ttf_forecaster import forecast_ttf
from contracts import evaluation_schema as schema

CONTRACTS = Path(__file__).resolve().parents[1] / "contracts"
REPORT = Path(__file__).resolve().parents[1] / "data" / "artifacts" / "evaluation_report.json"


def test_linear_ramp_is_extrapolated_exactly():
    result = forecast_ttf([0.1, 0.2, 0.3, 0.4, 0.5], window_seconds=30, threshold=0.8)
    assert result["status"] == "forecast" and result["method"] == "linear"
    assert result["ttf_seconds"] == pytest.approx(90, abs=1)


def test_accelerating_series_picks_exponential():
    result = forecast_ttf(np.expm1(0.4 * np.arange(8)), window_seconds=30, threshold=60)
    assert result["method"] == "exponential" and result["ttf_seconds"] > 0


@pytest.mark.parametrize("values,status", [
    ([0.1, 0.2], "insufficient_data"),
    ([0.0] * 8, "no_upward_trend"),
    ([0.4, 0.3, 0.2, 0.1], "no_upward_trend"),
    ([0, 0, 0, 0, 0.1], "no_upward_trend"),  # one blip is not a trend
    ([0.0, 0.9], "threshold_exceeded"),
    ([0.001, 0.002, 0.003, 0.004], "beyond_horizon"),
])
def test_ttf_statuses(values, status):
    result = forecast_ttf(values, window_seconds=300, threshold=0.8)
    assert result["status"] == status
    schema.TTFForecast.model_validate(result)


def test_bad_arguments_are_rejected():
    with pytest.raises(ValueError):
        forecast_ttf([1, 2], window_seconds=0, threshold=1)


def test_run_outcomes():
    seconds = np.arange(0, 100, 10.0)
    early = run_result("r", "disk_full", onset=80, alarm=30, seconds=seconds)
    assert (early["outcome"], early["lead_seconds"], early["lead_lines"]) == ("early", 50, 5)
    assert run_result("r", "disk_full", 30, 60, seconds)["outcome"] == "late"
    assert run_result("r", "disk_full", 30, None, seconds)["outcome"] == "missed"
    assert run_result("r", "machine_down", None, 30, seconds)["outcome"] == "alarm_without_onset"
    assert run_result("r", "normal", None, 30, seconds)["outcome"] == "false_alarm"


def test_classifier_metrics_match_contract():
    result = classification_metrics(CLASSES, CLASSES, np.eye(4))
    assert result["macro_f1"] == 1.0 and result["pr_auc"] == 1.0
    schema.ClassifierSection.model_validate(result)


def test_mock_matches_schema_and_is_marked():
    mock = schema.EvaluationReport.model_validate_json((CONTRACTS / "mock_evaluation_report.json").read_text())
    assert mock.is_mock and mock.classifier.status == "ok" and mock.runtime.status == "ok"


@pytest.mark.skipif(not REPORT.exists(), reason="run python -m app.ml.evaluate_all first")
def test_real_report_matches_schema():
    report = schema.EvaluationReport.model_validate_json(REPORT.read_text())
    assert not report.is_mock
    warning = report.early_warning
    assert warning.early + warning.late + warning.missed == warning.runs_with_onset


def test_typescript_fields_match_python():
    source = (CONTRACTS / "evaluation_report.ts").read_text()
    interfaces = dict(re.findall(r"export interface (\w+) \{(.*?)\n\}", source, re.S))
    for name, body in interfaces.items():
        fields = set(re.findall(r"^  (\w+):", body, re.M))
        assert fields == set(getattr(schema, name).model_fields), name
    assert "EvaluationReport" in interfaces and "TTFForecast" in interfaces


def test_exported_json_schema_is_current():
    saved = json.loads((CONTRACTS / "evaluation_report.schema.json").read_text())
    assert saved == schema.EvaluationReport.model_json_schema()


def test_trained_model_figures_come_from_the_model_card(tmp_path):
    models = Path(__file__).resolve().parents[1] / "app" / "ml" / "models_holdout"
    section = schema.TrainedModelSection.model_validate(trained_models_section(models))
    assert section.held_out_jobs == 4 and section.failure_type_accuracy > section.majority_baseline
    assert [p.log_seen_percent for p in section.early_warning] == [10, 25, 50, 75, 100]
    assert trained_models_section(tmp_path) is None  # no card, no figures
    (tmp_path / "model_card.json").write_text('{"metrics": {}}')
    assert trained_models_section(tmp_path) is None
