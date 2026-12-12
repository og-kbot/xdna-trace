#!/usr/bin/env python3
"""busy% gate spike — batched decode vs column utilization.

PRE-REGISTERED criteria (benchmarks/PROTOCOL.md, fresh-eyes D3):
  PASS requires (i) peak column utilization > 0% on >=2 consecutive
  samples, (ii) utilization scales monotonically with batch size
  {1, 4, 8}. Any other outcome is an honest negative and busy% stays
  out of the overlay.

Method: fire batch-size concurrent streaming requests (short-decode
shape), sample QUERY_SENSORS column utilization at ~4 Hz during the
batch window, take the peak run of consecutive nonzero samples per
batch. Sequential batches; per-batch peak recorded.
"""
import statistics
import subprocess
import sys
import threading
import time

sys.path.insert(0, "src")
from xdna_trace import doctor  # noqa: E402

URL = "http://127.0.0.1:13305/v1/chat/completions"
PROMPT = ("Explain the difference between a mutex and a semaphore. "
          "Explain the difference between a mutex and a semaphore.")
BATCHES = [1, 4, 8]
MAX_TOKENS = 128


def fire_batch(size, run_dir):
    """Launch `size` concurrent requests; return after all complete."""
    procs = []
    for k in range(size):
        payload = run_dir / f"p-{size}-{k}.json"
        payload.write_text(__import__("json").dumps({
            "model": "gemma3-1b-FLM", "stream": True,
            "stream_options": {"include_usage": True},
            "messages": [{"role": "user", "content": PROMPT}],
            "max_tokens": MAX_TOKENS,
        }))
        procs.append(subprocess.Popen(
            ["curl", "-sN", "-m", "300", URL,
             "-H", "Content-Type: application/json",
             "-d", f"@{payload}", "-o",
             str(run_dir / f"sse-{size}-{k}.jsonl")]))
    t0 = time.monotonic()
    for p in procs:
        p.wait()
    return time.monotonic() - t0


def sample_during(fn):
    """Sample column utilization at ~4 Hz while fn() runs."""
    samples, stop = [], threading.Event()

    def loop():
        while not stop.is_set():
            try:
                sensors, _ = doctor._sensor_probe(doctor._find_accel_dev())
                cols = [s["input"] for s in sensors.values()
                        if s["type"] == doctor.SENSOR_TYPE_COLUMN_UTILIZATION]
                pw = [s["input"] for s in sensors.values()
                      if s["type"] == doctor.SENSOR_TYPE_POWER]
                samples.append((time.monotonic(), max(cols or [0]),
                                pw[0] if pw else None))
            except OSError:
                pass
            stop.wait(0.25)

    t = threading.Thread(target=loop, daemon=True)
    t.start()
    dur = fn()
    stop.set()
    t.join()
    return samples, dur


def peak_consecutive_nonzero(samples):
    """Longest run of consecutive >0% samples and its peak value."""
    best_len, best_peak, cur_len, cur_peak = 0, 0.0, 0, 0.0
    for _, c, _ in samples:
        if c > 0:
            cur_len += 1
            cur_peak = max(cur_peak, c)
            best_len, best_peak = max(best_len, cur_len), max(best_peak,
                                                              cur_peak)
        else:
            cur_len, cur_peak = 0, 0.0
    return best_len, best_peak


def main():
    from pathlib import Path
    run_dir = Path(__file__).parent / "runs" / \
        time.strftime("busygate-%Y%m%d-%H%M%S")
    run_dir.mkdir(parents=True, exist_ok=False)
    dev = doctor._find_accel_dev()
    results = {}
    for size in BATCHES:
        samples, dur = sample_during(
            lambda s=size: fire_batch(s, run_dir))
        run_len, peak = peak_consecutive_nonzero(samples)
        mws = [p for _, _, p in samples if p]
        results[size] = {"peak": peak, "run": run_len,
                         "n_samples": len(samples), "wall_s": round(dur, 1),
                         "median_mw": statistics.median(mws) if mws else None}
        print(f"batch={size}: peak util {peak:.1f}% "
              f"(run {run_len} samples), wall {dur:.1f}s, "
              f"{results[size]['median_mw']} mW median")
    ok_i = all(r["peak"] > 0 and r["run"] >= 2 for r in results.values())
    vals = [results[b]["peak"] for b in BATCHES]
    ok_ii = all(vals[i] < vals[i + 1] for i in range(len(vals) - 1))
    print(f"(i) >0% for >=2 consecutive samples in every batch: "
          f"{'PASS' if ok_i else 'FAIL'}")
    print(f"(ii) monotonic with batch size {vals}: "
          f"{'PASS' if ok_ii else 'FAIL'}")
    verdict = "PASS" if (ok_i and ok_ii) else "FAIL"
    print(f"busy% gate verdict: {verdict}")
    import json
    (run_dir / "results.json").write_text(json.dumps(
        {"results": results, "verdict": verdict}, indent=1))


if __name__ == "__main__":
    main()
