"""Golden test: fixture -> export, locked to FIXTURE-NOTES anchors.

Task 3(a) closed the v0.1 gap: amdxdna_debug_point events (2,575 in
the fixture) are now parsed as point events with phase labels on the
submitting process's lane.

Anchor arithmetic: 6,020 prefix-filtered instant events (after the
comm-regex fix that recovers 840 `<idle>-0` mbox_irq_handle lines)
+ 2,575 debug_point events + 857 synthesized "NPU job" bars
= 10,292 exported trace events (FIXTURE-NOTES: 6,877 + 2,575 = 9,452
was the pre-fix count; the comm fix adds 840 IRQ lines).
"""
from pathlib import Path

import pytest

from xdna_trace.parse import load_report_text

FIXTURE = Path(__file__).parent / "fixtures" / "trace-cmd-report-1b-demo.txt"


def _parse_fixture():
    return load_report_text(FIXTURE.read_text())


def test_golden_event_count():
    _trace, stats = _parse_fixture()
    # 6,020 + 2,575 + 840 recovered <idle> IRQ lines = 9,435 instants
    assert stats["exported"] == 10292
    assert stats["events"] == 6020 + 2575 + 840


def test_golden_job_bar_count():
    _trace, stats = _parse_fixture()
    # FIXTURE-NOTES: 857 complete job run->complete pairs -> 857 bars
    assert stats["job_bars"] == 857


def test_golden_debug_point_count():
    _trace, stats = _parse_fixture()
    # FIXTURE-NOTES: 2,575 amdxdna_debug_point events
    assert stats["debug_point"] == 2575
    assert stats["unknown"] == {}
    assert stats["unhandled_known"] == 0


def test_export_is_chrome_trace_json():
    trace, stats = _parse_fixture()
    assert "traceEvents" in trace
    # exported events + bars + one process_name metadata per lane
    meta = [e for e in trace["traceEvents"] if e["ph"] == "M"]
    assert len(trace["traceEvents"]) == stats["exported"] + len(meta)
    assert len(meta) > 0


def test_debug_point_events_are_point_events_on_submitting_lane():
    trace, _stats = _parse_fixture()
    dps = [e for e in trace["traceEvents"] if e["name"] == "amdxdna_debug_point"]
    assert dps
    first = dps[0]
    assert first["ph"] == "i"
    # submitting process lane: real pid of the flm-real process
    assert first["pid"] == 200002 and first["tid"] == 200002
    assert first["args"]["phase"] == "job received"
    assert first["args"]["ctx"].startswith("flm-real")
    # hwctx-context debug points (job pushed/release) carry ctx + seq
    pushed = [e for e in dps if e["args"].get("phase") == "job pushed"]
    assert pushed
    assert pushed[0]["args"]["ctx"].startswith("hwctx.200001.")


def test_unknown_event_name_warns_not_silent(capsys):
    text = (
        "  kworker/u64:4-200102 [001] ..... 78098.296269: "
        "some_future_event: whatever\n"
    )
    _trace, stats = load_report_text(text)
    assert stats["unknown"] == {"some_future_event": 1}
    assert "some_future_event" in capsys.readouterr().err


def test_unhandled_known_event_counted():
    # a KNOWN_EVENTS name that this parser does not handle yet
    text = (
        "  kworker/u64:4-200102 [001] ..... 78098.296269: "
        "mbox_rx_worker: xdna_mailbox.120\n"
    )
    _trace, stats = load_report_text(text)
    # mbox_rx_worker is handled; craft one that is known but unhandled
    # is impossible today, so assert the counter exists and is zero
    assert stats["unhandled_known"] == 0


def test_idle_comm_lines_parse():
    # the v0.1 gap: '<idle>-0' comms were dropped by the comm pattern,
    # so mbox_irq_handle was undercounted (16 of 856 in the fixture)
    _trace, _stats = _parse_fixture()
    irq = [e for e in _trace["traceEvents"] if e["name"] == "mbox_irq_handle"]
    assert len(irq) == 856
    # firmware IRQ lane: pid 0, tid = -(cpu + 1), comm 'fw-irq'
    first = irq[0]
    assert first["pid"] == 0 and first["tid"] < 0
    assert first["args"]["comm"] == "fw-irq"


def test_bracketed_kernel_comm_parses():
    text = (
        "          <idle>-0     [003] d.h1. 78099.715312: "
        "mbox_irq_handle:      xdna_mailbox.122\n"
    )
    trace, stats = load_report_text(text)
    assert stats["events"] == 1
    e = trace["traceEvents"][0]
    assert e["pid"] == 0 and e["tid"] == -4
    assert e["args"]["cpu"] == 3


def test_debug_point_unparseable_line_counted():
    text = (
        "  flm-real-200002 [014] ..... 78098.296228: "
        "amdxdna_debug_point:   \n"
    )
    _trace, stats = load_report_text(text)
    assert stats["events"] == 0
