"""Golden test: fixture -> export, locked to FIXTURE-NOTES anchors.

This locks in the v0.1 behavior-preserving port, *including* its
known gap: amdxdna_debug_point events (2,575 in the fixture) are
dropped by the prototype's xdna_*/mbox_* prefix filter. Task 3(a)
closes the gap deliberately in a separate commit with updated
anchors (6,877 + 2,575 = 9,452 parsed events).

Anchor arithmetic: the fixture text contains 6,020 prefix-matching
instant events; adding the 857 synthesized "NPU job" bars gives the
6,877 "parsed events" of FIXTURE-NOTES (the count is over exported
trace events, excluding process_name metadata).
"""
from pathlib import Path

from xdna_trace.parse import load_report_text

FIXTURE = Path(__file__).parent / "fixtures" / "trace-cmd-report-1b-demo.txt"


def _parse_fixture():
    return load_report_text(FIXTURE.read_text())


def test_golden_event_count():
    _trace, stats = _parse_fixture()
    # FIXTURE-NOTES: 6,877 parsed events = 6,020 instant + 857 bars
    assert stats["exported"] == 6877
    assert stats["events"] == 6020


def test_golden_job_bar_count():
    _trace, stats = _parse_fixture()
    # FIXTURE-NOTES: 857 complete job run->complete pairs -> 857 bars
    assert stats["job_bars"] == 857


def test_export_is_chrome_trace_json():
    trace, stats = _parse_fixture()
    assert "traceEvents" in trace
    # exported events + bars + one process_name metadata per lane
    meta = [e for e in trace["traceEvents"] if e["ph"] == "M"]
    assert len(trace["traceEvents"]) == stats["exported"] + len(meta)
    assert len(meta) > 0


def test_debug_point_gap_locked():
    """Prototype drops amdxdna_debug_point; assert the known behavior."""
    _trace, stats = _parse_fixture()
    assert stats["events"] == 6020  # 9,452 - 2,575 dropped
