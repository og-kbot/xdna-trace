"""Offline tests for the M-A2 span model and join layer (Task 1)."""
import pytest

from xdna_trace import spans
from xdna_trace.spans import (
    RequestSpan,
    clock_from_trace,
    join_spans,
    monotonic_to_wall_ns,
    wall_to_monotonic_ns,
)

CLOCK = {"realtime_ns": 1_797_000_000_000_000_000, "monotonic_ns": 80_000_000_000_000}


def ev(ts_ns, name="xdna_job"):
    return {"name": name, "ph": "i", "ts": ts_ns, "pid": 1, "tid": 1, "args": {}}


# --- clock offset math ------------------------------------------------


def test_wall_to_monotonic_round_trips():
    wall = CLOCK["realtime_ns"] + 123_456_789
    mono = wall_to_monotonic_ns(wall, CLOCK)
    assert mono == CLOCK["monotonic_ns"] + 123_456_789
    assert monotonic_to_wall_ns(mono, CLOCK) == wall


def test_offset_is_sampled_pair_difference():
    # journal wall time -> monotonic lands inside a span built from the
    # same wall time (the whole point of the join)
    wall_start = CLOCK["realtime_ns"] + 1_000_000_000
    span = RequestSpan(
        pid=200101,
        tid=200101,
        start_ns=wall_to_monotonic_ns(wall_start, CLOCK),
        end_ns=wall_to_monotonic_ns(wall_start + 2_500_000_000, CLOCK),
        request_id="req-1",
    )
    joined = join_spans([span], [ev(span.start_ns), ev(span.end_ns), ev(span.end_ns + 1)])
    assert joined[0]["event_count"] == 2  # boundaries inclusive, outside excluded


def test_clock_from_trace_requires_metadata():
    with pytest.raises(spans.MissingClockMetadata, match="clock metadata"):
        clock_from_trace({"traceEvents": []})
    with pytest.raises(spans.MissingClockMetadata, match="refusing to guess"):
        clock_from_trace({"traceEvents": [], "clock": {"realtime_ns": 1}})
    assert clock_from_trace({"clock": dict(CLOCK)}) == CLOCK


# --- join containment --------------------------------------------------


def test_join_assigns_inside_and_excludes_outside():
    span = RequestSpan(1, 1, 100, 200, "req-1")
    events = [ev(50), ev(100), ev(150), ev(200), ev(250)]
    joined = join_spans([span], events)
    assert [e["ts"] for e in joined[0]["events"]] == [100, 150, 200]


def test_join_reports_empty_spans_not_drops():
    s1 = RequestSpan(1, 1, 100, 200, "req-1")
    s2 = RequestSpan(1, 1, 500, 600, "req-2")
    joined = join_spans([s1, s2], [ev(150)])
    assert [j["span"].request_id for j in joined] == ["req-1", "req-2"]
    assert joined[0]["event_count"] == 1
    assert joined[1]["event_count"] == 0
    assert joined[1]["events"] == []


def test_join_uses_ns_contract_on_event_ts():
    # trace JSON ts is microseconds; join requires ns — a µs-scale event
    # inside an ns-scale span must NOT match (guards unit mistakes)
    span = RequestSpan(1, 1, 100_000, 200_000, "req-1")
    joined = join_spans([span], [ev(150)])  # 150 ns, way below 100 µs
    assert joined[0]["event_count"] == 0


def test_span_duration():
    span = RequestSpan(1, 1, 1_000_000_000, 3_553_000_000, "req-1")
    assert span.duration_ns == 2_553_000_000
