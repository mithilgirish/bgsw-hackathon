"""Hand-written Hadoop lines for the watchdog tests (not real data)."""

AM = "container_1_0001_01_000001"
TASK = "attempt_1_0001_m_000000_0"


def line(second: int, level: str, logger: str, message: str) -> str:
    stamp = f"2015-10-17 10:{second // 60:02d}:{second % 60:02d},000"
    return f"{stamp} {level} [main] org.apache.hadoop.{logger}: {message}"


def silent_task_log(last_progress: int = 20, end: int = 200) -> list[str]:
    """A task that starts, reports progress, then goes quiet."""
    return [
        line(0, "INFO", "mapreduce.v2.app.MRAppMaster", "Created MRAppMaster for application x"),
        line(5, "INFO", "mapreduce.v2.app.job.impl.TaskAttemptImpl",
             f"TaskAttempt: [{TASK}] using containerId: [container_1_0001_01_000002 on NM: [MSRA-SA-39.corp:1]"),
        line(10, "INFO", "mapreduce.v2.app.job.impl.TaskAttemptImpl",
             f"{TASK} TaskAttempt Transitioned from ASSIGNED to RUNNING"),
        line(last_progress, "INFO", "mapred.TaskAttemptListenerImpl", f"Progress of TaskAttempt {TASK} is : 0.5"),
        line(end, "INFO", "mapreduce.v2.app.MRAppMaster", "still alive"),
    ]
