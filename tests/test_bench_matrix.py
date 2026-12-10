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
        # the workload command's curl writes the SSE stream — simulate
        script = argv.cmd[-1]
        sse_path = script.split("-o ")[1].split(";")[0].strip()
        Path(sse_path).write_text("data: {}\n\n")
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


RESP = None  # SSE mode: usage comes from the journal telemetry line

JOURNAL = (
    "Dec 10 02:51:01 arch lemond[2775]: 2026-12-10 02:51:01.844 [Info] "
    "(Server) POST /api/v1/chat/completions - Streaming\n"
    "Dec 10 02:51:03 arch lemond[2775]: 2026-12-10 02:51:03.844 [Info] "
    "(Server) Streaming completed - 200 OK\n"
    "Dec 10 02:51:03 arch lemond[2775]: 2026-12-10 02:51:03.900 [Info] "
    "(Telemetry) Inference completed: model=gemma3:1b, tokens=79 "
    "(in=15, out=64), ttft=0.493s, tps=40.0\n"
)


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
    j = tmp_path / "j.txt"
    j.write_text(JOURNAL)
    rc = bench_matrix.main(["--outdir", str(tmp_path / "m"), "--runs",
                            "2", "--journal", str(j),
                            "--models", "gemma3-1b-FLM",
                            "--classes", "short-decode"])
    assert rc == 0
    rows = json.load(open(tmp_path / "m" / "cells.json"))
    assert len(rows) == 2
    assert all(r["status"] == "ok" for r in rows)
    # five numbers present, derived ones traceable
    r = rows[0]
    assert r["energy_per_token_mj"] == pytest.approx(3960.0 / 64)
    # derived in the harness from energy_mj + telemetry tokens
    assert r["completion_tokens"] == 64
    assert r["ttft_ms"] == pytest.approx(493.0)
    assert r["tok_per_s"] == pytest.approx(40.0)
    assert r["decode_power_mw"] == 1980
    assert r["idle_baseline_mw"] == 273.0
    # summary carries median+IQR shape
    draft = (tmp_path / "m" / "RESULTS-draft.md").read_text()
    assert "1980.00 ±0.00" in draft
    # (the n=1, no-IQR path was validated live in the smoke cell —
    # two identical fakes here always show ±0.00)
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
    j = tmp_path / "j.txt"
    j.write_text(JOURNAL)
    rc = bench_matrix.main(["--outdir", str(tmp_path / "m"), "--runs",
                            "2", "--journal", str(j),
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
    j = tmp_path / "j.txt"
    j.write_text(JOURNAL)
    rc = bench_matrix.main(["--outdir", str(tmp_path / "m"), "--runs",
                            "3", "--journal", str(j),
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
                            "1", "--journal", "journald",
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
    monkeypatch.setattr(bench_matrix, "snapshot_journal",
                        lambda outdir: "/dev/null")
    rc = bench_matrix.main(["--outdir", str(tmp_path / "m"), "--runs",
                            "1", "--journal", "journald",
                            "--models", "gemma3-1b-FLM",
                            "--classes", "short-decode"])
    assert rc == 0
    rows = json.load(open(tmp_path / "m" / "cells.json"))
    assert rows[0]["status"] == "no request energy in correlated output"


def test_parse_telemetry():
    import tempfile, pathlib
    j = pathlib.Path(tempfile.mkdtemp()) / "j.txt"
    j.write_text(JOURNAL)
    u = bench_matrix.parse_telemetry(str(j))
    assert u == {"completion_tokens": 64, "ttft_ms": 493.0,
                 "tok_per_s": 40.0}
    j.write_text("nothing here\n")
    assert bench_matrix.parse_telemetry(str(j)) is None
