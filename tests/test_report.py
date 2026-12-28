"""Report tests against the fixture-derived JSON with hand-computed
anchors (computed once from the seed fixture; see FIXTURE-NOTES).

Fixture anchors (xdna_job run->signaling-fence pairs):
    857 pairs, window 5.983780 s
    busy  = sum(dur)/window  = 154.9035 %
    p50 / p95 / max (nearest-rank) = 15.730 / 17.773 / 18.157 ms
    dispatch = 857 / 5.983780   = 143.22 /s
    CAND-1 split (submit = run->sent, device = sent->fence):
    857 complete, 2 no-fence (run+sent, no fence), 0 anomaly
    submit p50 / max                 = 0.023 / 0.071 ms
    device p50 / p95 / max           = 15.698 / 17.760 / 18.145 ms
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
from xdna_trace import bounds as bounds_mod
from xdna_trace import report as report_mod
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


def test_split_anchors(trace_json):
    """CAND-1 fixture anchors (computed once from the seed fixture,
    recorded in FIXTURE-NOTES like the busy/latency anchors)."""
    s = summarize(json.loads(trace_json.read_text()))
    split = s["split"]
    assert split["n_complete"] == 857
    assert split["n_no_fence"] == 2
    assert split["n_anomaly"] == 0
    assert round(split["submit_ms"]["p50"], 3) == 0.023
    assert round(split["submit_ms"]["max"], 3) == 0.071
    assert round(split["device_ms"]["p50"], 3) == 15.698
    assert round(split["device_ms"]["p95"], 3) == 17.760
    assert round(split["device_ms"]["max"], 3) == 18.145
    assert split["definitions"] == report_mod.SPLIT_DEFINITIONS_NOTE


def test_split_definitions_single_source(trace_json):
    """CAND-1 DoD 2: text and --json render the SAME constant from the
    same split dict; the note is defined once (grep-able)."""
    s = summarize(json.loads(trace_json.read_text()))
    split = s["split"]
    assert split["definitions"] == report_mod.SPLIT_DEFINITIONS_NOTE
    text = report_mod._fmt(s)
    assert report_mod.SPLIT_DEFINITIONS_NOTE in text
    src = Path(report_mod.__file__).read_text()
    assert src.count("no-fence jobs = failed submit OR trace truncation") == 1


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
    assert "Split (complete jobs): submit p50/max 0.023/0.071 ms" in out
    assert "device p50/p95/max 15.70/17.76/18.14 ms" in out
    assert "No-fence jobs:         2" in out
    assert "Mailbox IRQ:        856" in out
    assert "flm-real-200002: 857 jobs" in out


def test_report_json_output(trace_json, capsys):
    rc = main(_args(str(trace_json), json_flag=True))
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["jobs"] == 857
    assert data["latency_ms"]["p50"] == 15.730
    assert data["split"]["n_complete"] == 857
    assert data["split"]["n_no_fence"] == 2
    assert data["split"]["n_anomaly"] == 0
    assert data["split"]["definitions"] == report_mod.SPLIT_DEFINITIONS_NOTE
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


# --- Frame disclosure (docs/DESIGN.md §FRAME) ----------------------------------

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


# --- CAND-1: submit vs device split (docs/DESIGN.md §CAND1) -------------------

def _job(ts, ctx, seq, phase, hwctx="hwctx.1.1"):
    return {
        "name": "xdna_job", "ph": "i", "ts": ts, "pid": 1, "tid": -1,
        "args": {"fence_ctx": ctx, "fence_seqno": seq, "phase": phase,
                 "hwctx": hwctx},
    }


def _write_trace(tmp_path, events):
    p = tmp_path / "trace.json"
    p.write_text(json.dumps({"traceEvents": events, "clock": {}}))
    return p


def test_split_no_fence_disclosed(tmp_path, capsys):
    """CAND-1 DoD 3: run+sent without a fence is counted and disclosed
    in both text and --json; exit 0."""
    events = [
        _job(0.0, 1, 1, "job run"),
        _job(100.0, 1, 1, "sent to device"),
        _job(2100.0, 1, 1, "signaling fence"),
        _job(3000.0, 1, 2, "job run"),
        _job(3100.0, 1, 2, "sent to device"),
    ]
    p = _write_trace(tmp_path, events)
    assert main(_args(str(p), json_flag=True)) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["split"]["n_complete"] == 1
    assert data["split"]["n_no_fence"] == 1
    assert data["split"]["n_anomaly"] == 0
    assert main(_args(str(p))) == 0
    out = capsys.readouterr().out
    assert "Split (complete jobs):" in out
    assert "No-fence jobs:         1" in out
    assert "failed submit or trace truncation — indistinguishable" in out


def test_split_anomaly_fence_without_sent(tmp_path, capsys):
    """CAND-1 DoD 4: fence without sent-to-device -> anomaly count plus
    the driver-source disclosure note, exit 0."""
    events = [
        _job(0.0, 1, 1, "job run"),
        _job(100.0, 1, 1, "sent to device"),
        _job(2100.0, 1, 1, "signaling fence"),
        _job(4000.0, 1, 2, "job run"),
        _job(6000.0, 1, 2, "signaling fence"),
    ]
    p = _write_trace(tmp_path, events)
    assert main(_args(str(p), json_flag=True)) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["split"]["n_anomaly"] == 1
    assert data["split"]["n_complete"] == 1
    assert main(_args(str(p))) == 0
    out = capsys.readouterr().out
    assert "Anomaly jobs:          1" in out
    assert "fence without sent-to-device — unexpected per driver source" in out
    assert "report this trace" in out


def test_split_old_trace_omitted_with_note(tmp_path, capsys):
    """CAND-1 DoD 5: zero sent-to-device events -> split section omitted
    entirely + disclosed note, exit 0 (never invented)."""
    events = [
        _job(0.0, 1, 1, "job run"),
        _job(2000.0, 1, 1, "signaling fence"),
    ]
    p = _write_trace(tmp_path, events)
    assert main(_args(str(p), json_flag=True)) == 0
    data = json.loads(capsys.readouterr().out)
    assert "split" not in data
    assert data["split_note"] == (
        "no sent-to-device events in trace — split unavailable")
    assert main(_args(str(p))) == 0
    out = capsys.readouterr().out
    assert "Split (complete jobs):" not in out
    assert "note: no sent-to-device events in trace — split unavailable" in out


def test_e4_ignores_sent_ts_additive_key(trace_json):
    """CAND-1 DoD 6: job_pairs' new sent_ts key is additive; E4's
    phase decomposition is identical with the key stripped."""
    from xdna_trace import phases
    trace = json.loads(trace_json.read_text())
    events = [e for e in trace["traceEvents"]
              if isinstance(e, dict) and e.get("ph") == "i"]
    pairs = report_mod.job_pairs(events)
    assert pairs and all("sent_ts" in d for d in pairs)
    stripped = [
        {k: v for k, v in d.items() if k != "sent_ts"} for d in pairs
    ]
    ts = [e["ts"] for e in events]
    span = (min(ts), max(ts))
    section_new, note_new = phases.decompose(
        pairs, events, completion_tokens=857, span_us=span)
    section_old, note_old = phases.decompose(
        stripped, events, completion_tokens=857, span_us=span)
    assert json.dumps(section_new, sort_keys=True) == json.dumps(
        section_old, sort_keys=True)
    assert note_new == note_old


def test_split_stray_classes_counted_and_disclosed(tmp_path):
    """Review amendment (CAND1-SPEC): sent+fence without run (head
    truncation) and run-without-sent (dropped event) must be counted
    and disclosed — a job may not vanish from every number."""
    from xdna_trace import report as report_mod
    ev = [
        {"name": "xdna_job", "ph": "i", "ts": 1.0, "pid": 1, "tid": -1,
         "args": {"fence_ctx": 1, "fence_seqno": 1, "phase": "job run",
                  "hwctx": "hwctx.1.1"}},
        {"name": "xdna_job", "ph": "i", "ts": 2000.0, "pid": 1, "tid": -1,
         "args": {"fence_ctx": 1, "fence_seqno": 1,
                  "phase": "sent to device", "hwctx": "hwctx.1.1"}},
        {"name": "xdna_job", "ph": "i", "ts": 3000.0, "pid": 1, "tid": -1,
         "args": {"fence_ctx": 1, "fence_seqno": 1,
                  "phase": "signaling fence", "hwctx": "hwctx.1.1"}},
        # head-truncated: sent+fence, no run
        {"name": "xdna_job", "ph": "i", "ts": 1.5, "pid": 1, "tid": -1,
         "args": {"fence_ctx": 2, "fence_seqno": 2,
                  "phase": "sent to device", "hwctx": "hwctx.1.1"}},
        {"name": "xdna_job", "ph": "i", "ts": 2.5, "pid": 1, "tid": -1,
         "args": {"fence_ctx": 2, "fence_seqno": 2,
                  "phase": "signaling fence", "hwctx": "hwctx.1.1"}},
        # run-only: dropped sent event
        {"name": "xdna_job", "ph": "i", "ts": 3.0, "pid": 1, "tid": -1,
         "args": {"fence_ctx": 3, "fence_seqno": 3, "phase": "job run",
                  "hwctx": "hwctx.1.1"}},
    ]
    s = report_mod.summarize({"traceEvents": ev, "clock": {}})
    assert s["split"]["n_complete"] == 1
    assert s["split"]["n_no_run"] == 1
    assert s["split"]["n_run_only"] == 1
    text = report_mod._fmt(s)
    assert "head-truncated" in text and "run-only" in text
    # jobs counted = complete + all disclosed strays
    assert s["jobs"] == 1  # busy/latency base unchanged


def test_split_zero_complete_with_sent_renders_n_a(tmp_path):
    """Sent events present but zero complete jobs -> n/a fields, no
    crash (mirror of test_report_text_survives_zero_job_pairs)."""
    from xdna_trace import report as report_mod
    ev = [
        {"name": "xdna_job", "ph": "i", "ts": 1.0, "pid": 1, "tid": -1,
         "args": {"fence_ctx": 9, "fence_seqno": 1, "phase": "job run",
                  "hwctx": "hwctx.1.1"}},
        {"name": "xdna_job", "ph": "i", "ts": 2.0, "pid": 1, "tid": -1,
         "args": {"fence_ctx": 9, "fence_seqno": 1,
                  "phase": "sent to device", "hwctx": "hwctx.1.1"}},
    ]
    s = report_mod.summarize({"traceEvents": ev, "clock": {}})
    text = report_mod._fmt(s)
    assert "submit p50/max n/a/n/a ms" in text


# --- CAND-2: metadata-driven bound classification (docs/DESIGN.md §CAND2) -----

_CAND2_META = """# synthetic CAND-2 test metadata (hand-checkable, not gemma3-1b)
model: cand2-synthetic
clock_basis_hz: null
dram_bw_gbps: null
layers:
  - {name: "layer_a", m: 1, n: 100000, k: 2000, dtype_bytes: 1, class: gemv}
  - {name: "layer_b", m: 1, n: 100000, k: 6000, dtype_bytes: 1, class: gemv}
  - {name: "layer_c", m: 1, n: 100000, k: 25000, dtype_bytes: 1, class: gemv}
"""

# DRAM floors at BW=50 GB/s: 4.0 / 12.0 / 50.0 ms; compute floors are
# tiny, so binding = DRAM for all three.  Synthetic de-queued durations:
#   band 1 median 4.80 ms  -> R_mem 1.20
#   band 2 median 15.60 ms -> R_mem 1.30
#   band 3 median 55.00 ms -> R_mem 1.10
# total de-queued device time = 5*(4.8+15.6+55) = 377 ms
# completion tokens = 5 -> T_token = 75.4 ms; sum_floors = 66.0 ms
# R_agg = 75.4/66 = 1.1424 -> H1; jobs/token = 15/5 = 3 == layers/token
# predicted tok/s = 1000 / 66 = 15.1515; observed 12.5 -> ratio 1.212
# (within 2x gate; observed slower than floor is not a gate trigger)
_CAND2_BANDS_MS = [
    [4.70, 4.75, 4.80, 4.85, 4.90],
    [15.50, 15.55, 15.60, 15.65, 15.70],
    [54.50, 54.75, 55.00, 55.25, 55.50],
]


def _cand2_trace(tmp_path):
    events = []
    seq = 0
    t = 0.0
    for band in _CAND2_BANDS_MS:
        for dur_ms in band:
            dur_us = dur_ms * 1000.0
            events.append(_job(t, 7, seq, "job run"))
            events.append(_job(t + 100.0, 7, seq, "sent to device"))
            events.append(_job(t + 100.0 + dur_us, 7, seq, "signaling fence"))
            t += dur_us + 1000.0
            seq += 1
    p = tmp_path / "cand2-trace.json"
    p.write_text(json.dumps({"traceEvents": events, "clock": {}}))
    return p


def _cand2_args(trace, meta=None, blob=None, json_flag=False,
                correlated=None):
    class A:
        pass
    a = A()
    a.trace = str(trace)
    a.json = json_flag
    a.model_meta = str(meta) if meta is not None else None
    a.model_blob_bytes = blob
    a.fixed_overhead_us = None
    a.correlated = str(correlated) if correlated is not None else None
    a.phases = False
    return a


def _write_cand2_meta(tmp_path, text=_CAND2_META, name="cand2.meta.yaml"):
    p = tmp_path / name
    p.write_text(text)
    return p


def _cand2_corr(tmp_path, tokens=5, tok_s=12.5, name="cand2.correlated.json"):
    corr = tmp_path / name
    corr.write_text(json.dumps({"correlation": {"requests": [
        {"request_id": "req-1", "duration_s": 0.4, "jobs": 15,
         "lane_max_pct": 50.0,
         "completion_tokens": tokens, "tok_per_s": tok_s},
    ]}}))
    return corr


def test_cand2_bound_fixture_anchors_and_provenance(tmp_path, capsys):
    trace = _cand2_trace(tmp_path)
    meta = _write_cand2_meta(tmp_path)
    corr = _cand2_corr(tmp_path)
    rc = main(_cand2_args(trace, meta, blob=3_300_000_000,
                          json_flag=True, correlated=corr))
    assert rc == 0
    raw_out = capsys.readouterr().out
    data = json.loads(raw_out.split("\nRequests (correlated):")[0])
    b = data["bound"]
    assert b["model"] == "cand2-synthetic"
    assert b["meta_file"] == "cand2.meta.yaml"
    # DoD 3: metadata file copied VERBATIM into JSON (provenance)
    assert b["model_meta"] == meta.read_text()
    assert b["clusters"] == {"n": 3, "matched": 3, "unmatched": 0}
    assert [x["matched_layer"] for x in b["bands"]] == [
        "layer_a", "layer_b", "layer_c"]
    assert [round(x["median_ms"], 2) for x in b["bands"]] == [
        4.80, 15.60, 55.00]
    assert [round(x["r_mem"], 3) for x in b["bands"]] == [1.2, 1.3, 1.1]
    assert all(x["binding"] == "DRAM" for x in b["bands"])
    assert all(x["classification"] == "DRAM-bound" for x in b["bands"])
    # amendment v1.1 aggregate verdict path
    assert b["structural_gate"]["passed"] is True
    assert b["structural_gate"]["jobs_per_token"] == pytest.approx(3.0)
    assert b["structural_gate"]["layers_per_token"] == 3
    assert b["floors"]["per_token_binding_ms"] == pytest.approx(66.0)
    assert b["aggregate"]["t_token_ms"] == pytest.approx(75.4)
    assert b["aggregate"]["r_agg"] == pytest.approx(75.4 / 66.0)
    assert b["verdict"]["arm"] == "H1"
    assert b["verdict"]["withheld"] is False
    assert b["tok_s"]["predicted"] == pytest.approx(1000.0 / 66.0)
    assert b["tok_s"]["observed"] == pytest.approx(12.5)
    assert b["tok_s"]["ratio"] == pytest.approx((1000.0 / 66.0) / 12.5)
    assert b["tok_s"]["within_gate"] is True
    # constants + sources + thresholds + assumptions are all in JSON
    c = b["constants"]
    assert c["dram_bw_gbps"] == 50.0
    assert "LITERATURE [2]" in c["dram_bw_source"]
    assert c["thresholds"]["h1_mem_band_max"] == 1.5
    assert c["thresholds"]["h3_floor_ratio"] == 2.0
    assert c["thresholds"]["tok_s_gate_factor"] == 2.0
    assert "LITERATURE [2] Table 3" in c["tops_by_dtype_used"]["1.0"]["source"]
    joined = "\n".join(b["assumptions"])
    assert "activations omitted" in joined
    assert "BW 50 GB/s" in joined
    assert "pre-registered" in joined
    assert "R_agg" in joined

    # text renders the same facts from the same dict
    rc2 = main(_cand2_args(trace, meta, blob=3_300_000_000,
                           correlated=corr))
    assert rc2 == 0
    text = capsys.readouterr().out
    assert "Bound (cand2-synthetic, meta supplied: cand2.meta.yaml):" in text
    assert "clusters: 3 (matched 3; unmatched 0)" in text
    assert "\u2248 layer_a" in text and "R_mem 1.20" in text
    assert "R_agg: T_token 75.40 ms / sum_floors 66.00 ms = 1.14" in text
    assert "verdict: H1 (DRAM-bound)" in text
    assert "tok/s: predicted 15.2 vs observed 12.5" in text
    assert "within gate" in text
    for line in b["assumptions"]:
        assert line in text


def test_cand2_structural_gate_bundled_text_and_json(tmp_path, capsys):
    trace = _cand2_trace(tmp_path)
    meta = _write_cand2_meta(tmp_path)
    corr = _cand2_corr(tmp_path, tokens=100, tok_s=1.0,
                       name="bundled.correlated.json")
    rc = main(_cand2_args(trace, meta, blob=3_300_000_000,
                          json_flag=True, correlated=corr))
    assert rc == 0
    data = json.loads(
        capsys.readouterr().out.split("\nRequests (correlated):")[0])
    b = data["bound"]
    assert b["structural_gate"]["passed"] is False
    assert b["structural_gate"]["bundled"] is True
    assert b["clusters"]["matched"] == 0
    assert b["band_verdict"] is None
    assert "bundled: 0.15 jobs/token < 3 layers/token" in         b["structural_gate"]["message"]

    rc2 = main(_cand2_args(trace, meta, blob=3_300_000_000,
                           correlated=corr))
    assert rc2 == 0
    text = capsys.readouterr().out
    assert ("bundled: 0.15 jobs/token < 3 layers/token — per-layer "
            "matching not applicable") in text


def test_cand2_gate_failures_exit_1_named(tmp_path, capsys):
    trace = _cand2_trace(tmp_path)
    meta = _write_cand2_meta(tmp_path)
    rc = main(_cand2_args(trace, meta, blob=100))
    assert rc == 1
    err = capsys.readouterr().err
    assert "[blob-size]" in err
    assert "Traceback" not in err

    bad = _write_cand2_meta(tmp_path, "model: x\nlayers:\n  - not-a-flow\n",
                            name="bad.meta.yaml")
    rc = main(_cand2_args(trace, bad, blob=3_300_000_000))
    assert rc == 1
    err = capsys.readouterr().err
    assert "metadata-syntax" in err
    assert "Traceback" not in err

    cases = [
        ("no-layers", "model: x\nlayers:\n"),
        ("layer-class", _CAND2_META.replace("class: gemv}", "class: conv}")),
        ("layer-shape", _CAND2_META.replace("m: 1", "m: 0", 1)),
        ("dtype-bytes", _CAND2_META.replace("dtype_bytes: 1", "dtype_bytes: 0", 1)),
        ("layer-count", _CAND2_META.replace(
            "class: gemv}", "class: gemv, count: 0}", 1)),
    ]
    for gate, text in cases:
        mp = _write_cand2_meta(tmp_path, text, name=f"{gate}.meta.yaml")
        rc = main(_cand2_args(trace, mp, blob=3_300_000_000))
        assert rc == 1, gate
        err = capsys.readouterr().err
        assert f"[{gate}]" in err, (gate, err)
        assert "Traceback" not in err

    # negative --fixed-overhead-us refused with named gate, exit 1
    args = _cand2_args(trace, meta, blob=3_300_000_000)
    args.fixed_overhead_us = -1.0
    rc = main(args)
    assert rc == 1
    err = capsys.readouterr().err
    assert "[fixed-overhead]" in err
    assert "non-negative" in err


def test_cand2_absent_metadata_note_only(tmp_path, capsys):
    trace = _cand2_trace(tmp_path)
    rc = main(_cand2_args(trace))
    assert rc == 0
    out = capsys.readouterr().out
    assert ("Bound: no model metadata supplied — bound classification "
            "unavailable (--model-meta FILE)") in out
    rc = main(_cand2_args(trace, json_flag=True))
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert "bound" not in data


def test_cand2_old_trace_without_sent_no_crash(tmp_path, capsys):
    events = [
        _job(0.0, 1, 1, "job run"),
        _job(2000.0, 1, 1, "signaling fence"),
    ]
    p = _write_trace(tmp_path, events)
    rc = main(_cand2_args(p))
    assert rc == 0
    assert "no model metadata supplied" in capsys.readouterr().out


def test_cand2_old_trace_with_metadata_combination(tmp_path, capsys):
    events = [
        _job(0.0, 1, 1, "job run"),
        _job(2000.0, 1, 1, "signaling fence"),
    ]
    p = _write_trace(tmp_path, events)
    meta = _write_cand2_meta(tmp_path)
    rc = main(_cand2_args(p, meta, blob=3_300_000_000, json_flag=True))
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    b = data["bound"]
    assert b["clusters"]["n"] == 0
    assert b["verdict"]["arm"] == "withheld"
    assert b["verdict"]["reason"] == "no token count (pass --correlated with SSE)"
    assert b["structural_gate"]["bundled"] is True
    rc2 = main(_cand2_args(p, meta, blob=3_300_000_000))
    assert rc2 == 0
    text = capsys.readouterr().out
    assert "Bound (cand2-synthetic" in text
    assert "withheld — no token count" in text


def test_cand2_gate_withholds_observed_faster_than_floor_exit_0(
        tmp_path, capsys):
    trace = _cand2_trace(tmp_path)
    meta = _write_cand2_meta(tmp_path)
    # observed 40 tok/s vs predicted 15.15 -> observed >2x floor tok/s
    corr = _cand2_corr(tmp_path, tokens=5, tok_s=40.0,
                       name="suspect.correlated.json")
    rc = main(_cand2_args(trace, meta, blob=3_300_000_000,
                          json_flag=True, correlated=corr))
    assert rc == 0
    raw_out = capsys.readouterr().out
    data = json.loads(raw_out.split("\nRequests (correlated):")[0])
    b = data["bound"]
    assert b["verdict"]["arm"] == "withheld"
    assert b["verdict"]["withheld"] is True
    assert b["verdict"]["reason"] == "metadata suspect — bound claims withheld"
    assert b["tok_s"]["within_gate"] is False
    assert b["tok_s"]["observed_over_predicted"] > 2.0

    rc2 = main(_cand2_args(trace, meta, blob=3_300_000_000, correlated=corr))
    assert rc2 == 0
    text = capsys.readouterr().out
    assert "metadata suspect — bound claims withheld" in text
    assert "ratio" in text and "OUTSIDE gate" in text


def test_cand2_observed_slower_than_floor_h3_stands_exit_0(tmp_path, capsys):
    trace = _cand2_trace(tmp_path)
    meta = _write_cand2_meta(tmp_path)
    # tokens=2 -> T_token=188.5 ms vs floor 66 ms -> R_agg=2.86 -> H3;
    # observed 5 tok/s is slower than predicted 15.15 (old gate would
    # have wrongly withheld this H3 measurement)
    corr = _cand2_corr(tmp_path, tokens=2, tok_s=5.0,
                       name="slow.correlated.json")
    rc = main(_cand2_args(trace, meta, blob=3_300_000_000,
                          json_flag=True, correlated=corr))
    assert rc == 0
    raw_out = capsys.readouterr().out
    data = json.loads(raw_out.split("\nRequests (correlated):")[0])
    b = data["bound"]
    assert b["verdict"]["arm"] == "H3"
    assert b["verdict"]["withheld"] is False
    assert b["tok_s"]["within_gate"] is True

    rc2 = main(_cand2_args(trace, meta, blob=3_300_000_000, correlated=corr))
    assert rc2 == 0
    text = capsys.readouterr().out
    assert "verdict: H3 (neither floor explains)" in text
    assert "residual path (H3):" in text


def test_cand2_dequeued_primitive_matches_lane_union_c1_fixture():
    """Synthetic pipelined C1 pattern: 3-job cycles with 40 us staggered
    submissions and bracket containment.  Sum of de-queued durations per
    hwctx lane MUST equal the lane union used by busy_pct_by_lane, while
    raw sent->fence brackets double-count queue time."""
    events = []
    seq = 0
    for cycle in range(4):
        base = cycle * 100_000.0  # 100 ms between cycles
        # job A: 9 ms; job B submitted +40 us, queued behind A (ends 41 ms);
        # job C submitted +80 us, queued behind B (ends 50 ms)
        for off_us, end_us in ((0.0, 9000.0), (40.0, 41000.0),
                               (80.0, 50000.0)):
            ts = base + off_us
            events.append(_job(ts, 7, seq, "job run"))
            events.append(_job(ts, 7, seq, "sent to device"))
            events.append(_job(base + end_us, 7, seq, "signaling fence"))
            seq += 1
    trace = {"traceEvents": events, "clock": {}}
    recs = report_mod.dequeued_job_records(trace)
    assert len(recs) == 12
    sum_deq_ms = sum(r["dequeued_ms"] for r in recs)
    # 4 cycles * 50 ms lane union = 200 ms (raw brackets sum 399.52 ms)
    assert sum_deq_ms == pytest.approx(200.0)
    summary = summarize(trace)
    lane = summary["busy_pct_by_lane"][0]
    lane_union_us = lane["busy_pct"] / 100.0 * summary["window_s"] * 1e6
    assert sum_deq_ms * 1000.0 == pytest.approx(lane_union_us)
    # the old bracket sum double-counts queue time (C1)
    brackets_ms = []
    groups = report_mod._job_groups(events)
    for d in groups.values():
        brackets_ms.append((d["end"] - d["sent_ts"]) / 1000.0)
    assert sum(brackets_ms) == pytest.approx(399.52)
    assert sum(brackets_ms) > sum_deq_ms * 1.9


def test_cand2_real_capture_dequeued_constants():
    """Real 200tok capture anchors (computed once, FIXTURE-NOTES)."""
    runs = Path(__file__).parent.parent / "runs"
    trace_path = runs / "npu-clean-200tok-20261219.json"
    corr_path = runs / "npu-clean-200tok-20261219.correlated.json"
    if not trace_path.exists():
        pytest.skip("real capture not present")
    trace = json.loads(trace_path.read_text())
    corr = json.loads(corr_path.read_text())["correlation"]
    recs = report_mod.dequeued_job_records(trace)
    by_lane = {}
    for r in recs:
        by_lane.setdefault(r["hwctx"], []).append(r)
    lane14 = by_lane["hwctx.131385.14"]
    lane13 = by_lane["hwctx.131385.13"]
    assert len(lane14) == 407 and len(lane13) == 192
    assert sum(r["dequeued_ms"] for r in lane14) == pytest.approx(8640.053)
    assert sum(r["dequeued_ms"] for r in lane13) == pytest.approx(216.771)
    assert sum(r["dequeued_ms"] for r in recs) == pytest.approx(8856.824)

    # de-queued sum == union of sent->end intervals per lane exactly;
    # busy_pct_by_lane uses run->end union and differs only by submit time
    events = [e for e in trace["traceEvents"]
              if isinstance(e, dict) and e.get("ph") == "i"]
    pairs = report_mod._complete_pairs(report_mod._job_groups(events))
    for lane, dq_total, run_union, diff in (
        ("hwctx.131385.14", 8640.053, 8648.929, 8.876),
        ("hwctx.131385.13", 216.771, 219.512, 2.741),
    ):
        lane_pairs = [p for p in pairs
                      if p.get("hwctx") == lane and "sent_ts" in p]
        sent_end_union = report_mod._union_duration_us(
            [(p["sent_ts"], p["end"]) for p in lane_pairs]) / 1000.0
        assert sent_end_union == pytest.approx(dq_total)
        run_end_union = report_mod._union_duration_us(
            [(p["run"], p["end"]) for p in lane_pairs]) / 1000.0
        assert run_end_union == pytest.approx(run_union)
        assert run_end_union - dq_total == pytest.approx(diff)

    ctx = report_mod.bound_capture_context(
        trace, corr, [], sidecar_present=True)
    assert ctx["device_time_ms"] == pytest.approx(8847.373)
    assert ctx["decode_jobs"] == 406
    assert ctx["dominant_decode_lane"] == "hwctx.131385.14"
    ser = ctx["serialization"]
    assert ser["cycle_length_jobs"] == 3
    assert ser["stagger_us"] == pytest.approx(12.0, abs=1e-3)
    assert ser["stagger_max_us"] == pytest.approx(38.0, abs=1e-3)
    assert ser["jobs"] == 406
    assert ctx["capture"]["mbox_events"] == {
        "mbox_set_tail": 599, "mbox_set_head": 601,
        "mbox_rx_worker": 601, "mbox_irq_handle": 601,
    }
    assert ctx["capture"]["debug_points"] == 1799
    assert ctx["capture"]["correlated_window"] is True


def test_cand2_bound_text_reports_serialization_line():
    jobs = []
    for c in range(4):
        base = c * 1.0
        jobs.append({"sent_ms": base, "end_ms": base + 0.020})
        jobs.append({"sent_ms": base + 0.040, "end_ms": base + 0.500})
        jobs.append({"sent_ms": base + 0.080, "end_ms": base + 0.600})
    ser = bounds_mod.detect_cycle_structure(jobs)
    # build a minimal bound via analyze_bound to exercise fmt_bound
    meta = ("model: m\nclock_basis_hz: null\ndram_bw_gbps: null\n"
            "layers:\n  - {name: l1, m: 1, n: 1000, k: 1000, "
            "dtype_bytes: 1, class: gemv}\n")
    bound = bounds_mod.analyze_bound(
        meta, [0.024] * 4, blob_bytes=1_000_000, completion_tokens=1,
        device_time_ms=0.024, decode_jobs=4, serialization=ser)
    text = "\n".join(report_mod.fmt_bound(bound))
    assert "serialization: 3-job cycle detected, stagger 40.0 µs" in text


def test_cand2_unmatched_layer_list_bounded_text():
    layers = [
        f"- {{name: layer_{i:02d}, m: 1, n: 1000, k: 1000, "
        "dtype_bytes: 1, class: gemv, count: 2}"
        for i in range(12)
    ]
    meta = ("model: m\nclock_basis_hz: null\ndram_bw_gbps: null\n"
            "model_blob_bytes: 24000000\nlayers:\n"
            + "\n".join("  " + l for l in layers) + "\n")
    bound = bounds_mod.analyze_bound(
        meta, [0.024], blob_bytes=24_000_000, completion_tokens=1,
        device_time_ms=0.024, decode_jobs=1)
    # bundled (1 job/token < 24 instances/token) lists all as unmatched
    text = "\n".join(report_mod.fmt_bound(bound))
    assert "and 4 more" in text  # 12 layers -> 8 shown + 4 more


def _write_cand2_requests_corr(tmp_path, requests, name):
    p = tmp_path / name
    p.write_text(json.dumps({"correlation": {"requests": requests}}))
    return p


def test_cand2_t_token_telemetry_all_present_text_and_json(tmp_path, capsys):
    trace = _cand2_trace(tmp_path)
    meta = _write_cand2_meta(tmp_path)
    corr = _write_cand2_requests_corr(tmp_path, [
        {"request_id": "req-1", "duration_s": 0.4, "jobs": 8,
         "lane_max_pct": 50.0, "completion_tokens": 2,
         "prompt_tokens": 10, "decode_duration_s": 0.1,
         "prefill_duration_s": 0.05},
        {"request_id": "req-2", "duration_s": 0.4, "jobs": 7,
         "lane_max_pct": 50.0, "completion_tokens": 3,
         "prompt_tokens": 11, "decode_duration_s": 0.23,
         "prefill_duration_s": 0.06},
    ], "telemetry.correlated.json")
    rc = main(_cand2_args(trace, meta, blob=3_300_000_000,
                          json_flag=True, correlated=corr))
    assert rc == 0
    data = json.loads(
        capsys.readouterr().out.split("\nRequests (correlated):")[0])
    b = data["bound"]
    # sum decode 0.33 s / sum tokens 5 = 66 ms (not per-request average)
    assert b["t_token_source"] == "telemetry"
    assert b["t_token_ms"] == pytest.approx(66.0)
    assert b["aggregate"]["t_token_ms"] == pytest.approx(66.0)
    assert b["t_token_source"] == b["aggregate"]["t_token_source"]
    assert b["verdict"]["arm"] == "H1"
    assert b["verdict"]["r_agg"] == pytest.approx(1.0)
    assert b["t_token_note"] is None

    rc2 = main(_cand2_args(trace, meta, blob=3_300_000_000,
                           correlated=corr))
    assert rc2 == 0
    text = capsys.readouterr().out
    assert "R_agg: T_token 66.00 ms" in text
    assert "(source: telemetry)" in text
    assert "T_token note:" not in text


def test_cand2_t_token_any_missing_telemetry_downgrades_capture(
        tmp_path, capsys):
    trace = _cand2_trace(tmp_path)
    meta = _write_cand2_meta(tmp_path)
    corr = _write_cand2_requests_corr(tmp_path, [
        {"request_id": "req-1", "duration_s": 0.4, "jobs": 8,
         "lane_max_pct": 50.0, "completion_tokens": 2,
         "prompt_tokens": 10, "decode_duration_s": 0.1,
         "prefill_duration_s": 0.05},
        {"request_id": "req-2", "duration_s": 0.4, "jobs": 7,
         "lane_max_pct": 50.0, "completion_tokens": 3,
         "prompt_tokens": 11},
    ], "partial.correlated.json")
    rc = main(_cand2_args(trace, meta, blob=3_300_000_000,
                          json_flag=True, correlated=corr))
    assert rc == 0
    data = json.loads(
        capsys.readouterr().out.split("\nRequests (correlated):")[0])
    b = data["bound"]
    # whole capture downgraded: uses de-queued device time 377 / 5 = 75.4
    assert b["t_token_source"] == "span-dequeued"
    assert b["t_token_ms"] == pytest.approx(75.4)
    assert b["aggregate"]["t_token_source"] == "span-dequeued"
    assert "req-2" in b["t_token_note"]
    assert "decode_duration_s" in b["t_token_note"]

    rc2 = main(_cand2_args(trace, meta, blob=3_300_000_000,
                           correlated=corr))
    assert rc2 == 0
    text = capsys.readouterr().out
    assert "(source: span-dequeued)" in text
    assert "T_token note: telemetry incomplete" in text
    assert "req-2" in text


def test_cand2_t_token_absent_telemetry_and_no_tokens_labels(
        tmp_path, capsys):
    trace = _cand2_trace(tmp_path)
    meta = _write_cand2_meta(tmp_path)
    # correlated tokens but no telemetry at all -> span-dequeued with note
    corr = _cand2_corr(tmp_path)
    rc = main(_cand2_args(trace, meta, blob=3_300_000_000,
                          json_flag=True, correlated=corr))
    assert rc == 0
    data = json.loads(
        capsys.readouterr().out.split("\nRequests (correlated):")[0])
    b = data["bound"]
    assert b["t_token_source"] == "span-dequeued"
    assert b["t_token_ms"] == pytest.approx(75.4)
    assert "telemetry incomplete" in b["t_token_note"]

    # no correlated completion tokens at all -> span-raw label
    rc2 = main(_cand2_args(trace, meta, blob=3_300_000_000,
                           json_flag=True))
    assert rc2 == 0
    data2 = json.loads(capsys.readouterr().out)
    b2 = data2["bound"]
    assert b2["t_token_source"] == "span-raw"
    assert b2["t_token_ms"] is None
    assert b2["verdict"]["arm"] == "withheld"

    rc3 = main(_cand2_args(trace, meta, blob=3_300_000_000))
    assert rc3 == 0
    text = capsys.readouterr().out
    assert "(source: span-raw)" in text
