"""A tiny synthetic dataset in the real layout (not real data). Tests never call a real LLM."""
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.config import get_settings

LINE = "{ts} {level} [main] {component}: {message}"
FAULTY = "application_1445182159119_0004"
HEALTHY = "application_1445144423722_0021"


def stamp(seconds: int) -> str:
    return (datetime(2015, 10, 17, 15, 0) + timedelta(seconds=seconds)).strftime("%Y-%m-%d %H:%M:%S,000")


def write_app(root: Path, app: str, faulty: bool) -> str:
    folder = root / "raw" / "Hadoop" / app
    folder.mkdir(parents=True)
    container = app.replace("application", "container") + "_01_000001"
    lines = [LINE.format(ts=stamp(0), level="INFO", component="org.apache.hadoop.mapreduce.v2.app.job.impl.TaskAttemptImpl",
                         message=f"TaskAttempt: [attempt_1] using containerId: [{container} on NM: [MSRA-SA-41.corp:10769]")]
    for second in range(5, 300, 5):
        lines.append(LINE.format(ts=stamp(second), level="INFO", component="org.apache.hadoop.mapred.Task",
                                 message=f"Progress of TaskAttempt attempt_1 is : 0.{second}"))
        if faulty and second > 100:
            level = "FATAL" if second > 200 else "WARN"
            lines.append(LINE.format(ts=stamp(second + 1), level=level, component="org.apache.hadoop.hdfs.DFSClient",
                                     message="DataStreamer Exception"))
            lines += ["java.io.IOException: There is not enough space on the disk", "\tat x.Y.write(Y.java:1)"]
    (folder / f"{container}.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return f"{app}/{container}"


@pytest.fixture
def data_dir(tmp_path, monkeypatch) -> Path:
    data = tmp_path / "data"
    splits = data / "hadoop_loghub"
    splits.mkdir(parents=True)
    faulty, healthy = write_app(data, FAULTY, True), write_app(data, HEALTHY, False)
    (splits / "hadoop_test_abnormal_disk_full").write_text(f"{faulty},1 2 3\n")
    (splits / "hadoop_test_normal").write_text(f"{healthy},1 2 3\n")
    (tmp_path / "models").mkdir()
    monkeypatch.setenv("LOGPULSE_DATA_DIR", str(data))
    monkeypatch.setenv("LOGPULSE_MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("LLM_MODE", "auto")  # a developer's .env must not change what is tested
    monkeypatch.setenv("LLM_PROVIDER_NAME", "openai")
    monkeypatch.setenv("OLLAMA_BASE_URL", "")
    monkeypatch.setenv("AGENT_EXECUTOR", "thread")  # lets tests patch agent functions
    monkeypatch.delenv("CLASSIFIER_PATH", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("LIVE_LISTEN", raising=False)  # tests never open a network port
    monkeypatch.setenv("LIVE_TOKEN", "test-token")  # a developer's key must not change provider order
    return data


@pytest.fixture
def settings(data_dir):
    return get_settings()
