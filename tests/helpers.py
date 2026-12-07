from pathlib import Path

APP = "application_1_0001"
AM = "container_1_0001_01_000001"
TASK = "attempt_1_0001_m_000000_0"


def line(second: int, level: str, logger: str, message: str) -> str:
    stamp = f"2015-10-17 10:{second // 60:02d}:{second % 60:02d},000"
    return f"{stamp} {level} [main] org.apache.hadoop.{logger}: {message}"


def progress(second: int, value: float = 0.5) -> str:
    return line(second, "INFO", "TaskAttemptListenerImpl",
                f"Progress of TaskAttempt {TASK} is : {value}")


def silent_task_log(last_progress: int = 20, end: int = 200) -> list[str]:
    """A task that starts, reports progress, then goes quiet."""
    return [
        line(0, "INFO", "MRAppMaster", "Created MRAppMaster for application x"),
        line(10, "INFO", "TaskAttemptImpl",
             f"{TASK} TaskAttempt Transitioned from ASSIGNED to RUNNING"),
        progress(last_progress),
        line(end, "INFO", "MRAppMaster", "still alive"),
    ]


def write_app(root: Path, logs: dict[str, list[str]], app: str = APP) -> Path:
    app_dir = root / app
    app_dir.mkdir(parents=True)
    for container, lines in logs.items():
        (app_dir / f"{container}.log").write_text("\n".join(lines) + "\n")
    return app_dir
