from datetime import timedelta

from app.agents.ingestion import ingest
from app.utils.templates import Templates
from ml.watchdog import detect
from tests.helpers import AM, line, silent_task_log, write_app


def load(tmp_path, lines):
    return ingest(write_app(tmp_path, {AM: lines}), Templates(None)).events


def test_silent_task_alarms_after_threshold(tmp_path):
    events = load(tmp_path, silent_task_log(last_progress=20, end=200))
    start = events[0].timestamp
    [episode] = detect(events, events[-1].timestamp, 30)

    assert episode.alarm_at == start + timedelta(seconds=50)
    assert episode.silence_s == 180 and episode.ongoing


def test_result_at_now_ignores_the_future(tmp_path):
    events = load(tmp_path, silent_task_log())
    now = events[0].timestamp + timedelta(seconds=60)
    past_only = [e for e in events if e.timestamp <= now]

    assert detect(events, now, 30) == detect(past_only, now, 30)
    assert detect(events, now, 30)[0].silence_s == 40
    assert detect(events, now - timedelta(seconds=20), 30) == []


def test_finished_task_is_quiet(tmp_path):
    lines = silent_task_log()
    lines.insert(3, line(25, "INFO", "TaskAttemptImpl",
                         "attempt_1_0001_m_000000_0 TaskAttempt Transitioned from "
                         "RUNNING to SUCCESS_CONTAINER_CLEANUP"))
    events = load(tmp_path, lines)
    assert detect(events, events[-1].timestamp, 30) == []


def test_no_master_log_is_reported(tmp_path):
    events = load(tmp_path, [line(1, "INFO", "mapred.Task", "x")])
    assert detect(events, events[-1].timestamp, 30) is None
