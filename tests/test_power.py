"""v0.6.0 overlay tests: PowerSampler, sidecar schema, derived energy.

No hardware: the probe is injected; the fixture sidecar is synthesized
from the ma2-pair1 clock so integration arithmetic is checkable.
"""
import json

import pytest

from xdna_trace import doctor, power, report, correlate
from xdna_trace.cli import build_parser

FIX = "tests/fixtures"


def fake_probe(power_mw, cols=()):
    return (
        {
            "Total Power": {"type": doctor.SENSOR_TYPE_POWER,
                            "input": power_mw, "units": "mW"},
            **{f"Column {i} Utilization":
               {"type": doctor.SENSOR_TYPE_COLUMN_UTILIZATION,
                "input": c, "units": "%"} for i, c in enumerate(cols)},
        },
        ["MP-NPU Clock 1267 MHz", "H Clock 1810 MHz"],
    )


def test_sampler_records_grid_and_stops(tmp_path):
    s = power.PowerSampler(probe=lambda: fake_probe(1980), interval=0.01)
    s.start()
    import time

    time.sleep(0.08)
    s.stop()
    assert s.samples
    ok = [x for x in s.samples if "power_mw" in x]
    assert all("ioctl_us" in x and "t_mono_ns" in x for x in ok)
    assert s._errors == 0


def test_sampler_error_lines_not_silent(tmp_path):
    def bad():
        raise OSError("no accel device")

    s = power.PowerSampler(probe=bad, interval=0.01)
    s.start()
    import time

    time.sleep(0.08)
    s.stop()
    assert s._errors > 0
    assert any("error" in x for x in s.samples)


def test_sidecar_header_carries_clock(tmp_path):
    """D2: the sidecar carries the clock dict verbatim (F-01 lesson)."""
    clock = {"realtime_ns": 1, "monotonic_ns": 2, "drift_ns": 3,
             "offset_source": "trace_marker"}
    s = power.PowerSampler(probe=lambda: fake_probe(1000), interval=0.01)
    s.start()
    import time

    time.sleep(0.05)
    s.stop()
    path = tmp_path / "cap.power.jsonl"
    s.write_sidecar(str(path), clock)
    header = json.loads(open(path).readline())
    assert header["clock"] == clock
    assert header["interval_ms"] == 10
    assert header["kernel"]
    for line in open(path).readlines()[1:]:
        obj = json.loads(line)
        assert obj.get("v") == power.SIDECAR_VERSION
        if "power_mw" in obj:
            assert "ts_trace_us" in obj


def test_to_trace_us_applies_drift():
    clock = {"drift_ns": 2_000_000_000}  # 2 s lag, the F-1 magnitude
    assert power.to_trace_us(3_000_000_000, clock) == 1_000_000.0


def _synth_sidecar(tmp_path, trace_path, mw=1980):
    """Constant-mW sidecar spanning the fixture trace's job bars."""
    import os
    import shutil

    dst = tmp_path / "t.json"
    shutil.copy(trace_path, dst)
    trace = json.load(open(dst))
    bars = [e for e in trace["traceEvents"]
            if e.get("ph") == "X" and e.get("name") == "NPU job"]
    ts_all = [e["ts"] for e in trace["traceEvents"]
              if isinstance(e.get("ts"), (int, float))]
    t0, t1 = min(ts_all), max(ts_all)
    clock = trace["clock"]
    drift = clock.get("drift_ns", 0)
    path = str(dst)[: -len(".json")] + power.POWER_SUFFIX
    with open(path, "w") as fh:
        fh.write(json.dumps({"v": power.SIDECAR_VERSION, "clock": clock,
                             "interval_ms": 5, "kernel": "test"}) + "\n")
        t = t0 - 1000  # µs
        while t <= t1 + 1000:
            mono_ns = int(t * 1000 + drift)
            fh.write(json.dumps({
                "v": power.SIDECAR_VERSION, "t_mono_ns": mono_ns,
                "ts_trace_us": power.to_trace_us(mono_ns, clock),
                "ioctl_us": 1100, "power_mw": mw, "cols": [0, 0],
                "npu_clk_mhz": "1267", "h_clk_mhz": "1810",
            }, separators=(",", ":")) + "\n")
            t += 5_000  # 5 ms grid (dense enough for 16 ms job windows)
    return str(dst), path, mw


def test_report_energy_per_job_derived(tmp_path, capsys):
    dst, sc, mw = _synth_sidecar(tmp_path, f"{FIX}/ma2-pair1.json")
    args = build_parser().parse_args(["report", dst, "--json"])
    rc = report.main(args)
    assert rc == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["energy_per_job_mj_median"] > 0
    # spot-check the arithmetic: median job bar * constant mW / 1e6
    bars = sorted(
        e["dur"] / 1000.0  # µs -> ms
        for e in json.load(open(dst))["traceEvents"]
        if e.get("ph") == "X" and e.get("name") == "NPU job"
    )
    expected = mw * bars[len(bars) // 2] / 1000.0  # mW·ms -> mJ
    got = summary["energy_per_job_mj_median"]
    assert 0.5 * expected <= got <= 1.5 * expected  # grid quantization


def test_report_absent_sidecar_warns_not_fails(tmp_path, capsys):
    args = build_parser().parse_args(["report", f"{FIX}/ma2-pair1.json",
                                      "--json"])
    rc = report.main(args)
    assert rc == 0
    captured = capsys.readouterr()
    assert "no power sidecar" in captured.err
    summary = json.loads(captured.out)
    assert "energy_per_job_mj_median" not in summary


def test_correlate_energy_per_token_derived(tmp_path, capsys):
    dst, sc, mw = _synth_sidecar(tmp_path, f"{FIX}/ma2-pair1.json")
    out = tmp_path / "m.json"
    argv = ["correlate", dst, "--journal", f"{FIX}/ma2-lemond-journal.txt",
            "--sse", f"{FIX}/ma2_gen1.jsonl", "-o", str(out)]
    rc = correlate.main(build_parser().parse_args(argv))
    assert rc == 0
    merged = json.load(open(out))
    reqs = merged["correlation"]["requests"]
    r1 = next(r for r in reqs if r["request_id"] == "req-1")
    assert "energy_mj" in r1 and r1["energy_mj"] > 0
    assert r1["completion_tokens"] == 73
    expected = r1["energy_mj"] / 73
    assert r1["energy_per_token_mj"] == pytest.approx(expected)
    # stdout summary carries the derived figure
    assert "mJ/tok" in capsys.readouterr().out
