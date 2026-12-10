"""bench_matrix harness tests — offline, mains monkeypatched.

The fakes simulate the package entry points (record.main /
correlate.main) so the harness logic — cell iteration, five-number
extraction, failure recording, interrupt semantics, rc — is verified
without hardware. Per DESIGN-draft.md the harness must call those
mains; the fakes assert the argv shape so a regression to private
imports or subprocess shell-outs fails here.
"""
import json
import signal
import sys
import threading

import pytest
from pathlib import Path

sys.path.insert(0, "benchmarks")
import bench_matrix  # noqa: E402


def fake_record_main(mw):
    """Returns a record.main that validates argv, writes trace json +
    sidecar, and returns rc."""
    def fake(argv):
        # argv is the parsed Namespace the real record.main receives
        assert argv.cmd, "workload-command mode required (cmd=[--, sh, -c, script])"
        prefix = argv.prefix
        # the workload command's curl writes the response — simulate it
        resp = Path(prefix + "-resp.json")  # not the real name; the
        # harness derives it — easier: harness passes payload/resp paths
        # inside the sh -c string, so parse them back out
        script = argv.cmd[-1] if isinstance(argv.cmd, list) else argv.cmd
        resp_path = script.split("-o ")[1].split(";")[0].strip()
        json.dump(RESP, open(resp_path, "w"))
        import time as t
        t0 = 80847900000000.0  # µs trace axis, matches fixture clock
        with open(prefix + ".json", "w") as fh:
            json.dump({"traceEvents": [], "clock": {
                "realtime_ns": 1, "monotonic_ns": 2,
                "drift_ns": 0}}, fh)
        with open(prefix + ".power.jsonl", "w") as fh:
            fh.write(json.dumps({"v": 1, "clock": {"drift_ns": 0},
                                 "interval_ms": 250,
                                 "kernel": "test"}) + "\n")
            for k in range(20):
                ts = t0 + k * 250_000
                fh.write(json.dumps({
                    "v": 1, "t_mono_ns": int(ts * 1000),
                    "ts_trace_us": ts, "ioctl_us": 1100,
                    "power_mw": mw, "cols": [0],
                    "npu_clk_mhz": "1267", "h_clk_mhz": "1810",
                }, separators=(",", ":")) + "\n")
        return 0
    return fake


def fake_correlate_main(tokens=64):
    """correlate.main that reads the trace json, writes a correlated
    output with one energy-bearing request, returns 0."""
    def fake(argv):
        assert argv.journal, "--journal required"
        prefix = argv.trace[: -len(".json")]
        out = argv.output
        # read the sidecar's grid so windows overlap samples
        first = json.loads(open(prefix + ".power.jsonl").readlines()[1])
        ts = first["ts_trace_us"]
        with open(out, "w") as fh:
            json.dump({"correlation": {"requests": [{
                "request_id": "req-1",
                "start_ns": int(ts * 1000 + 1e9),   # 1 s in
                "end_ns": int(ts * 1000 + 3e9),     # 3 s long
                "duration_s": 2.0,
                "p50_ms": 16.1,
                "completion_tokens": tokens,
                "energy_mj": 3960.0,
                "energy_per_token_mj": 3960.0 / tokens,
            }]}}, fh)
        return 0
    return fake


RESP = {"usage": {"prefill_duration_ttft": 0.493,
                  "completion_tokens": 64,
                  "decoding_duration": 1.6,
                  "decoding_speed_tps": 40.0}}


@pytest.fixture
def wired(monkeypatch, tmp_path):
    """Patch the package mains + the idle baseline; return handles."""
    calls = {"record": [], "correlate": []}

    def rec(argv):
        calls["record"].append(argv)
        return fake_record_main(1980)(argv)

    def cor(argv):
        calls["correlate"].append(argv)
        return fake_correlate_main()(argv)

    monkeypatch.setattr(bench_matrix.record, "main", rec)
    monkeypatch.setattr(bench_matrix.correlate, "main", cor)
    monkeypatch.setattr(bench_matrix, "idle_baseline",
                        lambda s=30: 273.0)
    # tiny windows so tests are fast
    for c in bench_matrix.CLASSES.values():
        c["warmup_s"] = 0
        c["post_s"] = 0
    return {"calls": calls, "outdir": tmp_path}


def test_full_matrix_rows_and_summary(wired, tmp_path):
    rc = bench_matrix.main(["--outdir", str(tmp_path / "m"), "--runs",
                            "2", "--journal", "/dev/null",
                            "--models", "gemma3-1b-FLM",
                            "--classes", "short-decode"])
    assert rc == 0
    rows = json.load(open(tmp_path / "m" / "cells.json"))
    assert len(rows) == 2
    assert all(r["status"] == "ok" for r in rows)
    # five numbers present, derived ones traceable
    r = rows[0]
    assert r["energy_per_token_mj"] == pytest.approx(3960.0 / 64)
    assert r["ttft_ms"] == pytest.approx(493.0)
    assert r["tok_per_s"] == pytest.approx(64 / 1.6)
    assert r["decode_power_mw"] == 1980
    assert r["idle_baseline_mw"] == 273.0
    # summary carries median+IQR shape
    draft = (tmp_path / "m" / "RESULTS-draft.md").read_text()
    assert "±" in draft and "1980.00" in draft
    # the harness went through the package mains
    assert wired["calls"]["record"][0].command == "record"
    assert wired["calls"]["correlate"][0].command == "correlate"


def test_failed_run_recorded_matrix_continues(wired, monkeypatch, tmp_path):
    def rec(argv):
        wired["calls"]["record"].append(argv)
        if argv.prefix.endswith("-r2"):
            return 3  # this run fails
        return fake_record_main(1980)(argv)
    monkeypatch.setattr(bench_matrix.record, "main", rec)
    rc = bench_matrix.main(["--outdir", str(tmp_path / "m"), "--runs",
                            "2", "--journal", "/dev/null",
                            "--models", "gemma3-1b-FLM",
                            "--classes", "short-decode"])
    assert rc == 0  # matrix continued; failure recorded as a row
    rows = json.load(open(tmp_path / "m" / "cells.json"))
    assert rows[1]["status"].startswith("record failed rc=3")
    assert rows[0]["status"] == "ok"


def test_interrupt_stops_after_current_cell(wired, monkeypatch, tmp_path):
    import time as _t

    def rec(argv):
        _t.sleep(0.2)  # runs must outlast the interrupt timer
        return fake_record_main(1980)(argv)

    monkeypatch.setattr(bench_matrix.record, "main", rec)
    # patch signal.signal to capture the harness handler
    captured = {}
    monkeypatch.setattr(bench_matrix.signal, "signal",
                        lambda s, h: captured.setdefault(s, h))

    def trigger():
        captured[signal.SIGINT](signal.SIGINT, None)

    # first run completes, flag set, second run never starts
    t = threading.Timer(0.05, trigger)
    t.start()
    rc = bench_matrix.main(["--outdir", str(tmp_path / "m"), "--runs",
                            "3", "--journal", "/dev/null",
                            "--models", "gemma3-1b-FLM",
                            "--classes", "short-decode"])
    t.join()
    assert rc == 0
    rows = json.load(open(tmp_path / "m" / "cells.json"))
    assert len(rows) == 1  # stopped after the current cell
    assert rows[0]["status"] == "ok"


def test_harness_failure_returns_1(wired, monkeypatch, tmp_path):
    def rec(argv):
        raise RuntimeError("boom")
    monkeypatch.setattr(bench_matrix.record, "main", rec)
    rc = bench_matrix.main(["--outdir", str(tmp_path / "m"), "--runs",
                            "1", "--journal", "/dev/null",
                            "--models", "gemma3-1b-FLM",
                            "--classes", "short-decode"])
    assert rc == 1


def test_omitted_stays_omitted(wired, monkeypatch, tmp_path):
    """A run with no energy-bearing request is recorded as omitted —
    never interpolated (PROTOCOL.md hygiene)."""
    def cor(argv):
        wired["calls"]["correlate"].append(argv)
        out = argv.output
        with open(out, "w") as fh:
            json.dump({"correlation": {"requests": [
                {"request_id": "req-1", "energy_mj": None}]}}, fh)
        return 0
    monkeypatch.setattr(bench_matrix.correlate, "main", cor)
    rc = bench_matrix.main(["--outdir", str(tmp_path / "m"), "--runs",
                            "1", "--journal", "/dev/null",
                            "--models", "gemma3-1b-FLM",
                            "--classes", "short-decode"])
    assert rc == 0
    rows = json.load(open(tmp_path / "m" / "cells.json"))
    assert rows[0]["status"] == "no request energy in correlated output"
