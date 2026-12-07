from datetime import timedelta

from helpers import AM, line, silent_task_log

from app.utils import parsers, silence
from ml.watchdog import detect


def parse(tmp_path, lines):
    folder = tmp_path / "application_1_0001"
    folder.mkdir()
    (folder / f"{AM}.log").write_text("\n".join(lines) + "\n")
    return parsers.parse_files([folder / f"{AM}.log"])


def as_lines(events):
    return [silence._Line(r.event_id, r.ts.to_pydatetime(), r.raw_message, r.container_id) for r in events.itertuples()]


def test_silent_task_is_found_on_the_machine_that_ran_it(tmp_path):
    [task] = silence.silent_tasks(parse(tmp_path, silent_task_log(last_progress=20, end=300)))
    assert task["node"] == "MSRA-SA-39" and task["silence_seconds"] == 280
    assert task["alarm_at"] == task["last_seen"] + timedelta(seconds=silence.THRESHOLD_SECONDS)


def test_result_at_now_ignores_the_future(tmp_path):
    events = as_lines(parse(tmp_path, silent_task_log()))
    now = events[0].timestamp + timedelta(seconds=60)
    past_only = [e for e in events if e.timestamp <= now]
    assert detect(events, now, 30) == detect(past_only, now, 30)
    assert detect(events, now, 30)[0].silence_s == 40
    assert detect(events, now - timedelta(seconds=20), 30) == []


def test_finished_task_is_quiet(tmp_path):
    lines = silent_task_log(end=300)
    lines.insert(4, line(25, "INFO", "mapreduce.v2.app.job.impl.TaskAttemptImpl",
                         "attempt_1_0001_m_000000_0 TaskAttempt Transitioned from RUNNING to SUCCESS_CONTAINER_CLEANUP"))
    assert silence.silent_tasks(parse(tmp_path, lines)) == []


def test_no_master_log_gives_nothing(tmp_path):
    assert silence.silent_tasks(parse(tmp_path, [line(1, "INFO", "mapred.Task", "x")])) == []
