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
    assert all("t_mono_ns" in x for x in ok)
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
    
    with open(path, "w") as fh:
        s.write_sidecar(fh, clock)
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


def test_report_absent_sidecar_warns_not_fails(tmp_path, capsys):
    args = build_parser().parse_args(["report", f"{FIX}/ma2-pair1.json",
                                      "--json"])
    rc = report.main(args)
    assert rc == 0
    captured = capsys.readouterr()
    assert "no power sidecar" in captured.err
    summary = json.loads(captured.out)
    assert "energy_per_job_mj_median" not in summary

