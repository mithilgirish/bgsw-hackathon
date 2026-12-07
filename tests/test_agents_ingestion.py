from datetime import timedelta

import pyarrow.parquet as pq

from app.agents.ingestion import ingest, write_parquet
from app.utils.templates import Templates
from tests.helpers import AM, line, write_app


def test_stack_trace_stays_with_parent(tmp_path):
    app_dir = write_app(tmp_path, {AM: [
        line(1, "WARN", "hdfs.DFSClient", "DataStreamer Exception"),
        "java.net.NoRouteToHostException: No route to host",
        "\tat sun.nio.ch.SocketChannelImpl.checkConnect(Native Method)",
        line(2, "INFO", "mapred.Task", "fine"),
    ]})
    parsed = ingest(app_dir, Templates(None))

    assert (parsed.lines, parsed.continuation_lines, len(parsed.events)) == (4, 2, 2)
    warning = parsed.events[0]
    assert warning.exception_type == "NoRouteToHostException"
    assert warning.component == "DFSClient"
    assert "checkConnect" in warning.raw_message
    assert warning.categories == ("warning",)
    assert not parsed.events[1].is_significant


def test_key_event_categories(tmp_path):
    app_dir = write_app(tmp_path, {AM: [
        line(1, "WARN", "hdfs.DFSClient", "Slow ReadProcessor read fields took 41000ms"),
        line(2, "ERROR", "rm.RMContainerAllocator", "Timed out after 600 secs"),
    ]})
    slow, timeout = ingest(app_dir, Templates(None)).events

    assert slow.categories == ("warning", "slow")
    assert timeout.categories == ("error", "timeout")


def test_as_of_hides_later_events_and_parquet_round_trips(tmp_path):
    app_dir = write_app(tmp_path, {AM: [
        line(1, "INFO", "mapred.Task", "a"), line(50, "ERROR", "mapred.Task", "b"),
    ]})
    first = ingest(app_dir, Templates(None)).events[0]
    parsed = ingest(app_dir, Templates(None), as_of=first.timestamp + timedelta(seconds=10))
    assert [e.message for e in parsed.events] == ["a"]

    target = tmp_path / "out" / "events.parquet"
    write_parquet(parsed, target)
    table = pq.read_table(target)
    assert table.num_rows == 1
    assert {"error_code", "resource", "is_significant"} <= set(table.column_names)
