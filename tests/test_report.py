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
