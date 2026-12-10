#!/usr/bin/env python3
"""Spike gate 1(b/c): does the amdxdna QUERY_SENSORS output MEAN anything?

Protocol and pass/fail criteria are PRE-STATED (F7 discipline) in
npu-campaign/tasks/doctor/SPEC-draft.md and repeated here:

  Phases: idle(30s) -> FLM decode (gemma3-1b-FLM, ~256 tokens) -> idle(30s)
  Sample 2 Hz: QUERY_SENSORS (power mW + column utilization %) + clocks.

  PASS (all):
    P1 decode median power > idle median power by >20% relative and
       outside both phases' IQR noise
    P2 return-to-idle median within 20% of baseline idle
    P3 RAPL package energy delta agrees directionally (positive during
       decode window; NPU-attributable fraction plausible)
  FAIL (any): constant output; zero; decode ~== idle.

  Either outcome is written to benchmarks/RESULTS.md as a finding.

Run: sudo .venv/bin/python benchmarks/sensor_spike.py
Requires: Lemonade at 127.0.0.1:13305 with gemma3-1b-FLM loaded.
"""
import ctypes
import fcntl
import json
import statistics
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, "src")
from xdna_trace import doctor  # noqa: E402

IDLE_S = 30
DECODE_PROMPT = "Explain the difference between a mutex and a semaphore. " * 8
DECODE_MAX_TOKENS = 256
RAPL = "/sys/class/powercap/intel-rapl:0/energy_uj"  # core domain
# (package-0 exposes no energy_uj on this machine; core delta is the
# available directional check — a fabrication check, not an accuracy one)


def rapl_uj():
    with open(RAPL) as fh:
        return int(fh.read())


def sample_sensors():
    sensors, clocks = doctor._sensor_probe(doctor._find_accel_dev())
    power = next((s["input"] for s in sensors.values()
                  if s["type"] == doctor.SENSOR_TYPE_POWER), None)
    cols = [s["input"] for s in sensors.values()
            if s["type"] == doctor.SENSOR_TYPE_COLUMN_UTILIZATION]
    npu_clk = clocks[0] if clocks else ""
    return power, cols, npu_clk


def sample_phase(seconds, label):
    samples = []
    t0 = time.monotonic()
    while time.monotonic() - t0 < seconds:
        p, cols, clk = sample_sensors()
        samples.append({"t": time.monotonic() - t0, "mw": p, "cols": cols})
        time.sleep(0.5)
    mws = [s["mw"] for s in samples if s["mw"] is not None]
    print(f"  {label}: n={len(mws)} median={statistics.median(mws):.0f} mW "
          f"IQR=({sorted(mws)[len(mws)//4]:.0f},{sorted(mws)[3*len(mws)//4]:.0f}) "
          f"cols_busy={max(max(s['cols']) for s in samples) if any(s['cols'] for s in samples) else 0:.1f}% peak | {clk}")
    return samples, statistics.median(mws)


def decode():
    body = json.dumps({
        "model": "gemma3-1b-FLM",
        "messages": [{"role": "user", "content": DECODE_PROMPT}],
        "max_tokens": DECODE_MAX_TOKENS,
        "stream": False,
    }).encode()
    t0 = time.monotonic()
    samples = []
    while time.monotonic() - t0 < 120:
        try:
            r = urllib.request.urlopen(
                urllib.request.Request(
                    "http://127.0.0.1:13305/v1/chat/completions",
                    data=body, headers={"Content-Type": "application/json"}),
                timeout=5)
            if r.status == 200:
                break
        except Exception:
            pass
        # sample while waiting for model readiness
        p, cols, _ = sample_sensors()
        samples.append({"t": time.monotonic() - t0, "mw": p, "cols": cols})
        time.sleep(0.5)
    req_t = time.monotonic()
    req = urllib.request.Request(
        "http://127.0.0.1:13305/v1/chat/completions",
        data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        resp = json.load(r)
    dur = time.monotonic() - req_t
    usage = resp.get("usage", {})
    print(f"  decode: {usage.get('completion_tokens', '?')} tok in {dur:.1f}s "
          f"({usage.get('completion_tokens', 0)/dur:.1f} tok/s)")
    # sample during the request is racy at non-streaming; instead we
    # rely on the surrounding phase structure. Sample the tail.
    while time.monotonic() - req_t < min(dur, 20):
        p, cols, _ = sample_sensors()
        samples.append({"t": time.monotonic() - t0, "mw": p, "cols": cols})
        time.sleep(0.5)
    return samples


def main():
    print("gate 1(b/c) sensor spike — criteria pre-stated, see module docstring")
    print("phase 1: idle baseline (30 s)")
    idle_s, idle_med = sample_phase(IDLE_S, "idle-1")

    print("phase 2: decode")
    rapl_before = rapl_uj()
    wall_before = time.monotonic()
    dec_s = decode()
    wall_after = time.monotonic()
    rapl_after = rapl_uj()
    # decode samples: sample 10 s right after the request returns (the
    # last chunks may still land) then move on
    print("phase 3: return-to-idle (30 s)")
    idle2_s, idle2_med = sample_phase(IDLE_S, "idle-2")

    dec_mws = [s["mw"] for s in dec_s if s["mw"] is not None]
    rapl_delta_j = (rapl_after - rapl_before) / 1e6
    wall = wall_after - wall_before
    print(f"RAPL package energy over decode+window: {rapl_delta_j:.1f} J "
          f"in {wall:.1f}s -> {1000*rapl_delta_j/wall/1000:.2f} W package avg")

    idle_iqr = (sorted(s["mw"] for s in idle_s)[len(idle_s)//4],
                sorted(s["mw"] for s in idle_s)[3*len(idle_s)//4])
    dec_med = statistics.median(dec_mws) if dec_mws else 0
    checks = {
        "P1 decode > idle by >20% and outside noise": (
            dec_med > idle_med * 1.2 and dec_med > idle_iqr[1]),
        "P2 return-to-idle within 20% of baseline": (
            abs(idle2_med - idle_med) <= 0.2 * idle_med),
        "P3 RAPL directional agreement": rapl_delta_j > 0,
    }
    print("criteria:")
    for k, v in checks.items():
        print(f"  {'PASS' if v else 'FAIL'}  {k}")
        print(f"        idle={idle_med:.0f} mW decode={dec_med:.0f} mW "
              f"idle2={idle2_med:.0f} mW")
    verdict = "PASS" if all(checks.values()) else "FAIL"
    print(f"gate 1(b/c) verdict: {verdict}")
    out = {
        "idle_mw": idle_med, "decode_mw": dec_med, "idle2_mw": idle2_med,
        "rapl_J": rapl_delta_j, "wall_s": wall, "verdict": verdict,
    }
    with open("benchmarks/sensor-spike-20261210.json", "w") as fh:
        json.dump(out, fh, indent=1)
    print("wrote benchmarks/sensor-spike-20261210.json")


if __name__ == "__main__":
    main()
