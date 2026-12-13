#!/usr/bin/env python3
"""iGPU baseline per benchmarks/PROTOCOL-COMPARISON.md Amendment v0.9.0.

llama.cpp Vulkan backend (RADV) on the Radeon 860M. Measurement
discipline is REUSED from cpu_baseline.py, not reimplemented: same
RAPL package-0 plane (the 860M is package-powered), same wrap-aware
deltas, one continuous sampler per trial, baseline window before each
trial, warmup trial 0 (run + discarded, always), trim at boundary (b)
only after the request phase ends, per-request usage tokens.

Only the runtime differs: server on port 13307 with all layers off-
loaded to the Vulkan device (-ngl 99). Pre-registered pins (device,
RADV/Mesa version, llama.cpp build, flags) are recorded in the output
JSON; see the amendment for the plane statement.
"""
import argparse
import importlib.util
import json
import pathlib
import re
import statistics
import subprocess

_bench = pathlib.Path(__file__).parent


def _load_cpu_baseline():
    spec = importlib.util.spec_from_file_location(
        "cpu_baseline", _bench / "cpu_baseline.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cb = _load_cpu_baseline()
cb.URL = "http://127.0.0.1:13307/v1/chat/completions"  # iGPU server

MODEL = "gemma-3-1b-it-Q4_K_M.gguf"
MODEL_SHA256 = ("8ccc5cd1f1b3602548715ae25a66ed73fd5dc68a210412ee"
                "a643eb20eb75a135")
FLAGS = "--parallel 1 -c 8192 --temp 0.0 -ngl 99"

def parse_vulkaninfo(text):
    """Extract (deviceName, driverName, driverInfo) from
    `vulkaninfo --summary` output. Returns (device, driver) tuple of
    strings or None fields if absent — offline-safe, pure parsing."""
    def grab(key):
        m = re.search(rf"^\s*{key}\s+=\s+(.+)$", text, re.M)
        return m.group(1).strip() if m else None
    name, dn, di = grab("deviceName"), grab("driverName"), grab("driverInfo")
    driver = f"{dn} {di}" if dn else None
    return name, driver


def record_pins():
    """Query vulkaninfo for the RADV pin. Called lazily from main(), never
    at import (CI runs offline)."""
    try:
        out = subprocess.run(["vulkaninfo", "--summary"],
                             capture_output=True, text=True).stdout
        device, driver = parse_vulkaninfo(out)
    except FileNotFoundError:
        device, driver = None, None
    return device, driver


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--payload-dir", required=True)
    ap.add_argument("--sse-dir", required=True)
    args = ap.parse_args()
    pdir = pathlib.Path(args.payload_dir)
    sdir = pathlib.Path(args.sse_dir)
    sdir.mkdir(parents=True, exist_ok=True)
    payloads = sorted(pdir.glob("payload-transcript-*.json"))
    assert len(payloads) == cb.N_REQ, f"expected {cb.N_REQ} payloads"

    device, driver = record_pins()
    print(f"vulkan pin: {device} / {driver}")

    results = []
    # warmup trial 0: run + discarded BEFORE measurement, always
    # (Amendment v0.9.0; cold-start is physics, not a datapoint)
    for k, pl in enumerate(payloads, 1):
        cb.fire(str(pl), str(sdir / f"t0-{k:02d}.jsonl"))
        cb.time.sleep(cb.GAP_S)
    print("warmup trial 0 complete (discarded)")
    for trial in range(1, args.trials + 1):
        import threading
        samples, stop = [], threading.Event()
        state = {}                      # per-trial machine-state record

        def sampler():
            state["start"] = cb.capture_state()
            while not stop.is_set():
                p, c = cb.read_counters()
                samples.append((cb.time.monotonic(), p, c))
                stop.wait(0.25)
            state["end"] = cb.capture_state()

        th = threading.Thread(target=sampler, daemon=True)
        th.start()
        cb.time.sleep(cb.BASE_S)                # baseline window
        t_start = cb.time.monotonic()
        tokens = []
        for k, pl in enumerate(payloads, 1):
            tokens.append(cb.fire(str(pl),
                                  str(sdir / f"t{trial}-{k:02d}.jsonl")))
            cb.time.sleep(cb.GAP_S)
        t_req_end = cb.time.monotonic() - t_start
        cb.time.sleep(cb.TAIL_S)
        stop.set()
        th.join()
        samples.sort(key=lambda x: x[0])
        idle_w = cb.baseline_idle_w(samples, t_start)
        metrics = cb.trim_and_energy(samples, t_start, t_req_end, idle_w)
        metrics.update({"trial": trial, "tokens": tokens,
                        "t_req_end_s": round(t_req_end, 1),
                        "tok_ok": all(t is not None for t in tokens),
                        "state": state})
        results.append(metrics)
        with open(sdir / f"samples-t{trial}.jsonl", "w") as fh:
            for t, p, c in samples:
                fh.write(json.dumps({
                    "t_rel": round(t - t_start, 3), "t_abs": t,
                    "pkg_uj": p, "core_uj": c}) + "\n")
        print(f"trial {trial}: pkg {metrics['pkg_mJ']/1e3:.1f} J "
              f"({metrics['avg_pkg_W']:.1f} W avg, req phase "
              f"{metrics['t_req_end_s']:.1f} s, "
              f"{('tail cut at %.1f s' % metrics['t_cut_s']) if metrics['capped'] else 'NO CUT (uncapped)'}), "
              f"tok {tokens})")

    ok = [r for r in results if r["tok_ok"] and r["capped"]]
    out = {"device": device, "driver": driver,
           "model": MODEL, "model_sha256": MODEL_SHA256,
           "llama_cpp": "1.1.1 build 1579b02545 (GGML_VULKAN=ON)",
           "flags": FLAGS,
           "plane": "RAPL package-0 (shared with the CPU column)",
           "results": results}
    (sdir / "igpu_baseline.json").write_text(json.dumps(out, indent=1))
    if ok:
        per_task = [r["pkg_mJ"] / cb.N_REQ / 1e3 for r in ok]      # J
        per_tok = [r["pkg_mJ"] / 1e3 / sum(r["tokens"]) for r in ok]
        wall = [r["t_req_end_s"] / cb.N_REQ for r in ok]
        print(f"energy/task: median {statistics.median(per_task):.1f} J "
              f"(IQR {statistics.quantiles(per_task, n=4)[0]:.1f}-"
              f"{statistics.quantiles(per_task, n=4)[2]:.1f}); "
              f"energy/token: median {statistics.median(per_tok)*1000:.0f}"
              f" mJ; wall/task: median {statistics.median(wall):.1f} s")
    else:
        print("no capped trials with usage -> non-comparable")


if __name__ == "__main__":
    main()
