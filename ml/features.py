"""Causal sliding windows shared by the baseline builder and the anomaly agent."""

from bisect import bisect_left
from collections.abc import Iterator, Sequence
from datetime import datetime, timedelta

ALERT_LEVELS = ("WARN", "ERROR", "FATAL")


def windows(
    stamps: Sequence[datetime], start: datetime, now: datetime, size_s: int, stride_s: int
) -> Iterator[tuple[datetime, datetime, int, int]]:
    """Yield (window_start, window_end, first_index, end_index) for windows closed by `now`."""
    size, stride = timedelta(seconds=size_s), timedelta(seconds=stride_s)
    begin = start
    while begin + size <= now:
        end = begin + size
        yield begin, end, bisect_left(stamps, begin), bisect_left(stamps, end)
        begin += stride
