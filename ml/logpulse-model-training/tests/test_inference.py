"""Smoke tests for the packaged models.  Run from the project root:  pytest -q"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from logpulse_inference import LogPulsePredictor, summarize_for_llm  # noqa: E402

RAW = ROOT / "data" / "raw" / "hadoop_loghub"


def load_job(app_id, files=("hadoop_train", "hadoop_test_normal", "hadoop_test_abnormal")):
    """All containers of one job (a job's containers can be spread over several files)."""
    jobs = {}
    for fname in files:
        for line in open(RAW / fname, encoding="utf-8"):
            cid, seq = line.strip().split(",", 1)
            if cid.startswith(app_id + "/"):
                jobs[cid] = [int(x) for x in seq.split()]
    return jobs


@pytest.fixture(scope="module")
def predictor():
    return LogPulsePredictor(ROOT / "models", ROOT / "data" / "raw" / "templates" / "Hadoop_templates.csv")


def test_rejects_bad_input(predictor):
    for bad in ([], [0, 1], [1, 99999]):
        with pytest.raises(ValueError):
            predictor.analyze_container("app/container_x_01_000002", bad)


def test_container_output_contract(predictor):
    job = load_job("application_1445062781478_0011")
    cid, events = next(iter(job.items()))
    r = predictor.analyze_container(cid, events)
    for key in ["p_failure", "risk_level", "failure_type_proba", "evidence", "top_features", "anomaly_flags"]:
        assert key in r
    assert 0.0 <= r["p_failure"] <= 1.0
    assert r["risk_level"] in {"Low", "Medium", "High"}


def test_faulty_job_is_flagged_with_type(predictor):
    job = load_job("application_1445144423722_0022")   # network disconnection
    r = predictor.analyze_job("application_1445144423722_0022", job)
    assert r["job_risk"] in {"Medium", "High"}
    assert r["failure_type"] == "network_disconnection"
    assert "Evidence" in summarize_for_llm(r)


def test_normal_job_is_low_risk(predictor):
    job = load_job("application_1445062781478_0011")
    r = predictor.analyze_job("application_1445062781478_0011", job)
    assert r["job_risk"] == "Low"
