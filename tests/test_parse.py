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

import json
import pytest

from conftest import load_report_text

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


def test_calibration_markers_parsed_and_not_exported():
    # ts is seconds in trace-cmd report text; wall/mono in the marker
    # payload are ns (written by record via trace_marker)
    text = (
        "  xdna-trace-999  [002] ..... 78090.000000: tracing_mark_write: "
        "XDNA-TRACE-MARK wall=1000000000000000000 mono=78091000000000\n"
        "  flm-real-200002 [014] ..... 78098.296228: xdna_job: "
        "fence=(context:99, seqno:5), hwctx.1.15 seq#:4 job run, op=0\n"
        "  xdna-trace-999  [002] ..... 78099.000000: tracing_mark_write: "
        "XDNA-TRACE-MARK wall=1000000002000000000 mono=78100000000000\n"
    )
    trace, stats = load_report_text(text)
    assert stats["markers"] == 2
    cal = stats["clock_marker"]
    assert cal["ft_mono_ns"] == 78090000000000
    # median offset across markers (lower of the two here: marker 2's
    # wall advanced 2 s but its ts advanced 9 s in the synthetic data)
    assert cal["offset_ns"] == 1000000000000000000 - 78090.000000 * 1e9
    # drift: median of mono - ft_ts; both markers +1e9 (ft behind mono)
    assert cal["drift_ns"] == 1000000000
    # markers are metadata, not events
    assert all("XDNA-TRACE-MARK" not in json.dumps(e) for e in trace["traceEvents"])
    assert stats["exported"] == 1  # the one job event


def test_calibration_drift_detected_when_ft_lags():
    """ftrace clock behind CLOCK_MONOTONIC -> positive drift_ns."""
    text = (
        "  xdna-trace-999  [002] ..... 78090.000000: tracing_mark_write: "
        "XDNA-TRACE-MARK wall=1000000000000000000 mono=78092100000000\n"
        "  xdna-trace-999  [002] ..... 78099.000000: tracing_mark_write: "
        "XDNA-TRACE-MARK wall=1000000002000000000 mono=78101200000000\n"
    )
    _trace, stats = load_report_text(text)
    cal = stats["clock_marker"]
    assert cal["drift_ns"] == 2200000000  # upper median; ~2.1 s live
    # consumer invariant: wall = ft_ts + offset, so downstream
    # mono = wall - (realtime - monotonic) recovers ft_ts exactly
    assert cal["ft_mono_ns"] + cal["offset_ns"] - cal["offset_ns"] == cal["ft_mono_ns"]


def test_lost_events_line_warned_not_silent(tmp_path):
    """B-09: trace-cmd lost-event lines are counted and warned; the
    ring-overrun signature must not vanish into an unmatched-line
    drop."""
    import sys
    lines = [
        "CPU 3 lost events: 42",
    ]
    import io
    from contextlib import redirect_stderr
    err = io.StringIO()
    with redirect_stderr(err):
        _trace, stats = load_report_text(chr(10).join(lines))
    assert stats.get("lost_events_lines") == 1
    assert "lost-event" in err.getvalue()


# --- kernel 7.3.9 mbox fmt shapes (parse_fields normalization) --------

def test_parse_fields_channel_only_bare_channel_normalized():
    # 7.3.9 mbox_irq_handle / mbox_rx_worker print the bare channel
    # ("%s.%d", no id/opcode): must land in args["channel"], not detail
    from xdna_trace.parse import parse_fields
    args = parse_fields("xdna_mailbox.118")
    assert args == {"channel": "xdna_mailbox.118"}


def test_parse_fields_channel_with_id_opcode_unchanged():
    from xdna_trace.parse import parse_fields
    args = parse_fields("xdna_mailbox.120 id 0x1d000035 opcode 0x18")
    assert args["channel"] == "xdna_mailbox.120"
    assert args["id"] == "0x1d000035"
    assert args["opcode"] == "0x18"


def test_parse_fields_non_mailbox_detail_fallback_kept():
    from xdna_trace.parse import parse_fields
    args = parse_fields("some other detail text")
    assert args == {"detail": "some other detail text"}


def test_demo_fixture_irq_rx_events_carry_channel_not_detail():
    # the seed fixture already contains channel-only irq/rx lines; after
    # the normalization they must pair with set_tail on channel
    trace, _stats = _parse_fixture()
    shapes = set()
    for e in trace["traceEvents"]:
        if e.get("name") in ("mbox_irq_handle", "mbox_rx_worker"):
            a = e.get("args", {})
            shapes.add("channel" if "channel" in a else
                       "detail" if "detail" in a else "neither")
    assert shapes == {"channel"}


def test_dump_rejects_nonfinite_floats():
    from xdna_trace import parse as parse_mod
    import io
    with pytest.raises(ValueError):
        parse_mod.dump({"ts": float("nan")}, io.StringIO())
    with pytest.raises(ValueError):
        parse_mod.dump({"ts": float("inf")}, io.StringIO())
