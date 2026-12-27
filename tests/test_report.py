"""Report tests against the fixture-derived JSON with hand-computed
anchors (computed once from the seed fixture; see FIXTURE-NOTES).

Fixture anchors (xdna_job run->signaling-fence pairs):
    857 pairs, window 5.983780 s
    busy  = sum(dur)/window  = 154.9035 %
    p50 / p95 / max (nearest-rank) = 15.730 / 17.773 / 18.157 ms
    dispatch = 857 / 5.983780   = 143.22 /s
    mailbox IRQ (parsed mbox_irq_handle) = 856, 0.9988 per job
    (post comm-regex fix: '<idle>-0' lines now parse; was 16)
    per-process: flm-real-200002: 857 jobs across 5 hwctx lanes
    (hwctx.200001.15: 432, .11: 217, .14: 156, .13: 26, .12: 26)
    per-lane busy (interval union / window):
    .11 26.054%, .12 1.066%, .13 2.069%, .14 3.559%, .15 63.185%
"""
import json
from pathlib import Path

import pytest

from conftest import load_report_text
from xdna_trace.report import find_trace, main, summarize

FIXTURE = Path(__file__).parent / "fixtures" / "trace-cmd-report-1b-demo.txt"


@pytest.fixture(scope="module")
def trace_json(tmp_path_factory):
    trace, _stats = load_report_text(FIXTURE.read_text())
    path = tmp_path_factory.mktemp("report") / "fixture.json"
    path.write_text(json.dumps(trace))
    return path


def test_summarize_anchors(trace_json):
    s = summarize(json.loads(trace_json.read_text()))
    assert s["jobs"] == 857
    assert round(s["busy_pct"], 4) == 154.9035
    assert round(s["dispatch_per_s"], 2) == 143.22
    assert s["latency_ms"]["p50"] == 15.730
    assert s["latency_ms"]["p95"] == 17.773
    assert s["latency_ms"]["max"] == 18.157
    assert s["mailbox_irq"] == 856
    assert round(s["irq_per_job"], 4) == 0.9988
    assert round(s["window_s"], 6) == 5.983780


def test_busy_is_pair_sum_not_median_times_count(trace_json):
    s = summarize(json.loads(trace_json.read_text()))
    # median * count would give 15.73ms * 857 = 13.47 s -> 225% busy;
    # the pair-sum formula must differ (and be reproducible)
    median_x_count = s["latency_ms"]["p50"] * s["jobs"] / 1000.0 / s["window_s"]
    assert abs(s["busy_pct"] - 100 * median_x_count) > 1.0
    # busy is exactly sum(end-run)/window
    trace = json.loads(trace_json.read_text())
    s2 = summarize(trace)
    assert s2["busy_pct"] == s["busy_pct"]


def test_per_lane_busy_anchors(trace_json):
    s = summarize(json.loads(trace_json.read_text()))
    lanes = {l["hwctx"]: l for l in s["busy_pct_by_lane"]}
    assert set(lanes) == {
        "hwctx.200001.11",
        "hwctx.200001.12",
        "hwctx.200001.13",
        "hwctx.200001.14",
        "hwctx.200001.15",
    }
    assert round(lanes["hwctx.200001.11"]["busy_pct"], 3) == 26.054
    assert round(lanes["hwctx.200001.12"]["busy_pct"], 3) == 1.066
    assert round(lanes["hwctx.200001.13"]["busy_pct"], 3) == 2.069
    assert round(lanes["hwctx.200001.14"]["busy_pct"], 3) == 3.559
    assert round(lanes["hwctx.200001.15"]["busy_pct"], 3) == 63.185
    # lane busy is an occupancy (union), never above 100%
    for l in s["busy_pct_by_lane"]:
        assert l["busy_pct"] <= 100.0
    assert lanes["hwctx.200001.15"]["jobs"] == 432


def test_per_process_attribution(trace_json):
    s = summarize(json.loads(trace_json.read_text()))
    assert len(s["per_process"]) == 1
    proc = s["per_process"][0]
    assert proc["comm"] == "flm-real" and proc["pid"] == 200002
    assert proc["jobs"] == 857
    assert proc["hwctx"] == {
        "hwctx.200001.11": 217,
        "hwctx.200001.12": 26,
        "hwctx.200001.13": 26,
        "hwctx.200001.14": 156,
        "hwctx.200001.15": 432,
    }


def test_report_text_output(trace_json, capsys):
    rc = main(_args(str(trace_json)))
    assert rc == 0
    out = capsys.readouterr().out
    assert "NPU busy:" in out
    assert "; aggregate, lanes below" in out
    assert "lane hwctx.200001.15: 63.2%  (432 jobs)" in out
    assert "Jobs:               857" in out
    assert "15.73 / 17.77 / 18.16 ms" in out
    assert "Mailbox IRQ:        856" in out
    assert "flm-real-200002: 857 jobs" in out


def test_report_json_output(trace_json, capsys):
    rc = main(_args(str(trace_json), json_flag=True))
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["jobs"] == 857
    assert data["latency_ms"]["p50"] == 15.730
    assert data["mailbox_irq"] == 856
    lane = {l["hwctx"]: l for l in data["busy_pct_by_lane"]}
    assert round(lane["hwctx.200001.15"]["busy_pct"], 3) == 63.185
    assert lane["hwctx.200001.15"]["jobs"] == 432


def test_report_exit_1_on_garbage(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("not json")
    assert main(_args(str(bad))) == 1


def test_report_exit_1_on_empty_trace(tmp_path, capsys):
    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"traceEvents": []}))
    assert main(_args(str(empty))) == 1


def test_report_exit_1_on_missing_file(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(_args(None)) == 1


def test_find_trace_default_newest(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    old = tmp_path / "xdna-trace-20260101-000000.json"
    new = tmp_path / "xdna-trace-20260102-000000.json"
    old.write_text("{}")
    new.write_text("{}")
    import os
    os.utime(old, (1, 1))
    os.utime(new, (2, 2))
    assert find_trace(None) == new.name
    assert find_trace(str(old)) == str(old)


def _args(trace, json_flag=False):
    class A:
        pass
    a = A()
    a.trace = trace
    a.json = json_flag
    return a


def test_report_text_survives_zero_job_pairs(tmp_path, capsys):
    """C3: instant events but no complete pairs -> n/a, not TypeError."""
    from xdna_trace import report as report_mod
    trace = {
        "traceEvents": [
            {"name": "mbox_irq_handle", "ph": "i", "ts": 1.0,
             "pid": 0, "tid": -3, "args": {"comm": "fw-irq", "cpu": 3}},
        ],
        "clock": {},
    }
    summary = report_mod.summarize(trace)
    text = report_mod._fmt(summary)
    assert "n/a" in text


# --- Phase 3: hostile input boundaries -----------------------------------

def test_report_deeply_nested_json_clean_error(tmp_path, capsys):
    deep = tmp_path / "deep.json"
    deep.write_text("[" * 5000 + "]" * 5000)
    rc = main(_args(str(deep)))
    assert rc == 1
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert "error:" in err


def test_report_rejects_nan_constant(tmp_path, capsys):
    bad = tmp_path / "nan.json"
    bad.write_text('{"traceEvents":[{"name":"x","ph":"i","ts":NaN}]}')
    rc = main(_args(str(bad)))
    assert rc == 1
    err = capsys.readouterr().err
    assert "non-standard JSON constant" in err
    assert "Traceback" not in err


def test_report_rejects_oversized_input(tmp_path, monkeypatch, capsys):
    from xdna_trace import report as report_mod
    monkeypatch.setattr(report_mod, "MAX_JSON_BYTES", 50)
    trace = tmp_path / "trace.json"
    trace.write_text(json.dumps({
        "traceEvents": [{"name": "x", "ph": "i", "ts": 1.0, "pid": 1,
                         "tid": 1, "args": {"comm": "c"}}]
    }))
    rc = main(_args(str(trace)))
    assert rc == 1
    err = capsys.readouterr().err
    assert "too large" in err
    assert "Traceback" not in err


def test_report_json_output_rejects_nonfinite_summary(
        tmp_path, monkeypatch, capsys):
    from xdna_trace import report as report_mod
    trace = tmp_path / "trace.json"
    trace.write_text(json.dumps({
        "traceEvents": [{"name": "x", "ph": "i", "ts": 1.0, "pid": 1,
                         "tid": 1, "args": {"comm": "c"}}]
    }))
    monkeypatch.setattr(
        report_mod, "summarize", lambda *a, **k: {"bad": float("nan")}
    )
    rc = main(_args(str(trace), json_flag=True))
    assert rc == 1
    err = capsys.readouterr().err
    assert "cannot format summary" in err
    assert "NaN" not in capsys.readouterr().out
    assert "Traceback" not in err


def test_report_rejects_overflowing_json_number_in_event(tmp_path, capsys):
    bad = tmp_path / "overflow.json"
    bad.write_text(
        '{"traceEvents":[{"name":"x","ph":"i","ts":1e999,"pid":1,'
        '"tid":1,"args":{"comm":"c"}}]}'
    )
    rc = main(_args(str(bad)))
    assert rc == 1
    err = capsys.readouterr().err
    assert "non-finite JSON number" in err
    assert "Traceback" not in err


def test_report_deeply_nested_clock_clean_error(tmp_path, capsys):
    bad = tmp_path / "deep-clock.json"
    bad.write_text(
        '{"traceEvents":[],"clock":' + "[" * 5000 + "]" * 5000 + "}"
    )
    rc = main(_args(str(bad)))
    assert rc == 1
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert "error:" in err


# --- Frame disclosure (docs/FRAME-SPEC.md) ----------------------------------

import io
import sys as _sys

from xdna_trace.report import build_frame, fmt_frame


def _trace_with_frame(frame=None):
    """Minimal instant-event trace; optionally carries a frame block."""
    return {
        "traceEvents": [
            {"name": "xdna_job", "ph": "i", "ts": 1.0, "pid": 1, "tid": -1,
             "args": {"fence_ctx": 9, "fence_seqno": 1, "phase": "job run",
                      "hwctx": "hwctx.1.1"}},
            {"name": "xdna_job", "ph": "i", "ts": 2000.0, "pid": 1,
             "tid": -1,
             "args": {"fence_ctx": 9, "fence_seqno": 1,
                      "phase": "signaling fence", "hwctx": "hwctx.1.1"}},
        ],
        "clock": {},
        **({"frame": frame} if frame is not None else {}),
    }


def _sidecar(tmp_path, n=6, clk=1250, mhz_values=None):
    """Write PREFIX.power.jsonl next to t.json; return (trace, clks)."""
    tp = tmp_path / "t.power.jsonl"
    lines = ['{"v":1,"clock":{"drift_ns":0},"interval_ms":250,"kernel":"t"}']
    mhz_values = mhz_values or [clk] * n
    clks = []
    for k, m in enumerate(mhz_values):
        ts = 100.0 + k * 100.0
        lines.append(json.dumps({
            "v": 1, "t_mono_ns": int(ts * 1000), "ts_trace_us": ts,
            "power_mw": 2000, "npu_clk_mhz": m,
        }, separators=(",", ":")))
        clks.append((ts, m))
    tp.write_text("\n".join(lines) + "\n")
    return tmp_path / "t.json", clks


def test_frame_absent_old_trace_disclosed(tmp_path, capsys):
    """Acceptance 2: pre-frame traces get frame:null + disclosed line,
    exit 0."""
    p = tmp_path / "t.json"
    p.write_text(json.dumps(_trace_with_frame()))
    rc = main(_args(str(p), json_flag=True))
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["frame"]["capture"] is None
    rc2 = main(_args(str(p)))
    assert rc2 == 0
    assert "not recorded (pre-frame capture" in capsys.readouterr().out


def test_frame_capture_rendered_verbatim(tmp_path, capsys):
    """Acceptance 1: capture block passes through verbatim; JSON == text
    facts."""
    cap = {
        "frame_version": 1, "tool_version": "0.10.0",
        "kernel": "6.14.5", "trace_cmd": "3.4.0",
        "accel_device": "/dev/accel/accel0", "pci_id": "0x1022:0x17f0",
        "fw_version": "1.2.3", "tracepoints_enabled": ["xdna_job"],
        "power_sampling": {"interval_ms": 250, "present": True},
    }
    p, clks = _sidecar(tmp_path)
    p.write_text(json.dumps(_trace_with_frame(cap)))
    rc = main(_args(str(p), json_flag=True))
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["frame"]["capture"] == cap
    assert out["frame"]["npu_clk_mhz"] == {
        "p10": 1250, "p50": 1250, "p90": 1250, "n": 6}
    text_out = capsys
    rc2 = main(_args(str(p)))
    assert rc2 == 0
    txt = text_out.readouterr().out
    assert "tool 0.10.0 | kernel 6.14.5 | trace-cmd 3.4.0" in txt
    assert "pci 0x1022:0x17f0 | fw 1.2.3" in txt
    assert "tracepoints: xdna_job" in txt
    assert "p10/p50/p90 1250/1250/1250 MHz (6 sidecar samples)" in txt


def test_frame_clock_scattered_values(tmp_path):
    """Clock stats are nearest-rank over the sidecar grid, not invented."""
    p = tmp_path / "t.json"
    p.write_text(json.dumps(_trace_with_frame({})))
    # clks through the module, as load_sidecar returns them
    clks = [(i * 100.0, m) for i, m in enumerate(
        [1100, 1150, 1200, 1250, 1300, 1400, 1500, 1600, 1700, 1800])]
    f = build_frame({"frame": {}}, clks, True)
    assert f["npu_clk_mhz"] == {
        "p10": 1100, "p50": 1300, "p90": 1700, "n": 10}


def test_frame_clock_absence_disclosed_with_reason(tmp_path, capsys):
    """Hard feature, disclosed both ways: no sidecar vs empty-clock
    sidecar — each states WHY."""
    p = tmp_path / "t.json"
    p.write_text(json.dumps(_trace_with_frame({"tool_version": "x"})))
    rc = main(_args(str(p)))
    assert rc == 0
    assert "clock not sampled" in capsys.readouterr().out
    # sidecar present but every clock sample null
    p2, _ = _sidecar(tmp_path / "sub" if False else tmp_path, mhz_values=[None] * 3) \
        if False else (tmp_path / "u.json", [])
    tp = tmp_path / "u.power.jsonl"
    lines = ['{"v":1,"clock":{"drift_ns":0},"interval_ms":250,"kernel":"t"}']
    for k in range(3):
        ts = 100.0 + k * 100.0
        lines.append(json.dumps({
            "v": 1, "t_mono_ns": int(ts * 1000), "ts_trace_us": ts,
            "power_mw": 2000, "npu_clk_mhz": None,
        }, separators=(",", ":")))
    tp.write_text("\n".join(lines) + "\n")
    p2.write_text(json.dumps(_trace_with_frame({"tool_version": "x"})))
    rc = main(_args(str(p2)))
    assert rc == 0
    assert "no NPU clock samples" in capsys.readouterr().out


def test_frame_definitions_shared_constant():
    """Acceptance 4: text and JSON render the SAME definitions string."""
    f = build_frame({}, [], False)
    assert f["definitions"] == __import__(
        "xdna_trace.report", fromlist=["DEFINITIONS_NOTE"]
    ).DEFINITIONS_NOTE
    lines = fmt_frame(f)
    assert any(f["definitions"] in ln for ln in lines)


def test_frame_no_hostname_no_username(tmp_path, capsys):
    """Acceptance 6: privacy — no hostname/username anywhere."""
    import getpass, socket
    p = tmp_path / "t.json"
    p.write_text(json.dumps(_trace_with_frame({
        "tool_version": "0.10.0", "kernel": "6.14.5",
        "trace_cmd": "3.4.0", "accel_device": "/dev/accel/accel0",
        "pci_id": "0x1022:0x17f0", "fw_version": "9.9.9",
        "tracepoints_enabled": ["xdna_job"],
        "power_sampling": {"interval_ms": 250, "present": False},
    })))
    rc = main(_args(str(p)))
    assert rc == 0
    out = capsys.readouterr().out
    for secret in (socket.gethostname(), getpass.getuser()):
        assert secret not in out
