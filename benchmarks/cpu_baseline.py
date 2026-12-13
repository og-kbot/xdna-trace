#!/usr/bin/env python3
"""CPU baseline per benchmarks/PROTOCOL-COMPARISON.md (approved).

One continuous RAPL sampler per trial (baseline -> requests -> tail,
no clearing between phases — earlier versions lost the request-phase
samples to sampler restarts; see RESULTS.md). Wrap-aware deltas.
Trim (boundary b) only after the request phase ends.
"""
import argparse
import json
import pathlib
import statistics
import subprocess
import threading
import time
import urllib.request

RAPL_P = pathlib.Path("/sys/class/powercap/intel-rapl:0/energy_uj")
RAPL_C = pathlib.Path("/sys/class/powercap/intel-rapl:0:0/energy_uj")
# lazy: read at first use, not at import — keeps the module importable
# (and testable) on hosts without intel-rapl, e.g. CI runners
_rapl_range_cache = None

# machine-state snapshot sources; module attrs so tests can point them
# at fixture files (no real sysfs reads at import or test time)
CPUINFO_PATH = pathlib.Path("/proc/cpuinfo")
HWMON_ROOT = pathlib.Path("/sys/class/hwmon")
GOVERNOR_PATH = pathlib.Path(
    "/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")


def read_mhz(cpuinfo_path=None):
    """Per-CPU 'cpu MHz' values from /proc/cpuinfo (or a fixture
    path for tests)."""
    p = pathlib.Path(cpuinfo_path or CPUINFO_PATH)
    out = []
    try:
        lines = p.read_text().splitlines()
    except OSError:
        return None
    for line in lines:
        if line.startswith("cpu MHz"):
            try:
                out.append(float(line.split(":", 1)[1]))
            except ValueError:
                pass
    return out


def find_k10temp(hwmon_root=None):
    """Path to k10temp/temp1_input, or None if absent (offline-safe,
    pure path probing)."""
    root = pathlib.Path(hwmon_root or HWMON_ROOT)
    try:
        entries = sorted(root.glob("hwmon*"))
    except OSError:
        return None
    for h in entries:
        try:
            if (h / "name").read_text().strip() == "k10temp":
                return h / "temp1_input"
        except OSError:
            continue
    return None


def capture_state(cpuinfo_path=None, hwmon_root=None):
    """Machine-state snapshot: per-CPU MHz, k10temp Tctl (deg C),
    cpu0 scaling governor. Missing pieces degrade to None fields,
    not failures."""
    tctl_path = find_k10temp(hwmon_root)
    tctl = None
    if tctl_path is not None:
        try:
            tctl = int(tctl_path.read_text()) / 1000.0
        except (OSError, ValueError):
            tctl = None
    try:
        governor = GOVERNOR_PATH.read_text().strip()
    except OSError:
        governor = None
    return {"cpu_mhz": read_mhz(cpuinfo_path), "tctl_c": tctl,
            "governor": governor}


def rapl_range():
    global _rapl_range_cache
    if _rapl_range_cache is None:
        _rapl_range_cache = int(pathlib.Path(
            "/sys/class/powercap/intel-rapl:0/max_energy_range_uj").read_text())
    return _rapl_range_cache
URL = "http://127.0.0.1:13306/v1/chat/completions"
N_REQ = 10
TAIL_S = 120
BASE_S = 10
GAP_S = 2


def read_counters():
    return int(RAPL_P.read_text()), int(RAPL_C.read_text())


def delta(a, b):
    """Wrap-aware counter delta."""
    d = b - a
    rng = rapl_range()
    if d < 0 or d > rng // 2:
        d = (d + rng) % rng
    return d


def window_energy(samples, t0, t1):
    """Sum wrap-aware deltas for samples in [t0, t1]. Returns (mJ, J)."""
    sel = [(t, p, c) for t, p, c in samples if t0 <= t <= t1]
    tot_p = tot_c = 0.0
    for (ta, pa, ca), (tb, pb, cb) in zip(sel, sel[1:]):
        tot_p += delta(pa, pb)
        tot_c += delta(ca, cb)
    return tot_p / 1e3, tot_c / 1e6  # (mJ, J)


def fire(payload_path, sse_path):
    payload = json.loads(pathlib.Path(payload_path).read_text())
    payload["stream_options"] = {"include_usage": True}
    tmp = pathlib.Path(sse_path + ".req")
    tmp.write_text(json.dumps(payload))
    r = subprocess.run(["curl", "-sN", "-m", "300", URL,
                        "-H", "Content-Type: application/json",
                        "-d", f"@{tmp}", "-o", sse_path],
                       capture_output=True)
    tmp.unlink()
    out_tokens = None
    for line in open(sse_path):
        if '"usage"' in line:
            try:
                u = json.loads(line.removeprefix("data: ").strip())
                if u.get("usage"):
                    out_tokens = u["usage"]["completion_tokens"]
            except json.JSONDecodeError:
                pass
    return out_tokens


def trim_and_energy(samples, t_start, t_req_end, idle_w):
    """Shared boundary-(b) trim + window energy. Trim only after the
    request phase ends; smoothed 1-s W series (wrap-aware, 4-sample
    window); threshold + 5 s return-to-baseline rule."""
    thr = max(idle_w * 1.1, idle_w + 0.3)
    w_series = []
    for i in range(4, len(samples)):
        dt = samples[i][0] - samples[i - 4][0]
        dp = delta(samples[i - 4][1], samples[i][1])
        w_series.append((samples[i][0], dp / 1e6 / dt if dt else 0.0))
    t_cut = None
    for t, w in w_series:
        if t - t_start <= t_req_end + 2:
            continue                        # trim only after requests
        if w <= thr and len([x for x in w_series
                             if t <= x[0] <= t + 5
                             and x[1] <= thr]) >= 2:
            t_cut = t
            break
    capped = t_cut is not None
    if not capped:
        t_cut = samples[-1][0]
    pkg_mJ, core_J = window_energy(samples, t_start, t_cut)
    return {"pkg_mJ": pkg_mJ, "core_J": core_J,
            "avg_pkg_W": round(pkg_mJ / 1e3 / (t_cut - t_start), 1),
            "idle_w": round(idle_w, 1),
            "t_cut_s": round(t_cut - t_start, 1), "capped": capped}


def baseline_idle_w(samples, t_start):
    """Idle W from the pre-trial baseline window (pre-trim control)."""
    base = [s for s in samples if s[0] < t_start]
    if len(base) <= 2:
        return 4.0
    return (window_energy(base, base[0][0], base[-1][0])[0]
            / 1e3 / (base[-1][0] - base[0][0]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--threads", type=int, required=True)
    ap.add_argument("--payload-dir", required=True)
    ap.add_argument("--sse-dir", required=True)
    args = ap.parse_args()
    pdir = pathlib.Path(args.payload_dir)
    sdir = pathlib.Path(args.sse_dir)
    sdir.mkdir(parents=True, exist_ok=True)
    payloads = sorted(pdir.glob("payload-transcript-*.json"))
    assert len(payloads) == N_REQ, f"expected {N_REQ} payloads"

    results = []
    # per-trial machine-state record (trial start + end), filled by
    # the EXISTING sampler thread — no new threads
    # warmup trial 0: run + discarded BEFORE measurement, always
    # (PROTOCOL-COMPARISON.md §5; cold-start is physics, not a datapoint)
    for k, pl in enumerate(payloads, 1):
        fire(str(pl), str(sdir / f"t0-{k:02d}.jsonl"))
        time.sleep(GAP_S)
    print("warmup trial 0 complete (discarded)")
    for trial in range(1, args.trials + 1):
        samples, stop = [], threading.Event()
        state = {}

        def sampler():
            state["start"] = capture_state()
            while not stop.is_set():
                p, c = read_counters()
                samples.append((time.monotonic(), p, c))
                stop.wait(0.25)
            state["end"] = capture_state()

        th = threading.Thread(target=sampler, daemon=True)
        th.start()
        time.sleep(BASE_S)                      # baseline window
        t_start = time.monotonic()
        tokens = []
        for k, pl in enumerate(payloads, 1):
            tokens.append(fire(str(pl),
                               str(sdir / f"t{trial}-{k:02d}.jsonl")))
            time.sleep(GAP_S)
        t_req_end = time.monotonic() - t_start
        time.sleep(TAIL_S)
        stop.set()
        th.join()

        samples.sort(key=lambda x: x[0])
        idle_w = baseline_idle_w(samples, t_start)
        metrics = trim_and_energy(samples, t_start, t_req_end, idle_w)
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
        st0, st1 = state.get("start", {}), state.get("end", {})
        state_s = (f"tail cut at {metrics['t_cut_s']:.1f} s"
                   if metrics["capped"] else "NO CUT (uncapped)")
        m0 = st0.get("cpu_mhz") or [None]
        m1 = st1.get("cpu_mhz") or [None]
        print(f"trial {trial}: pkg {metrics['pkg_mJ']/1e3:.1f} J "
              f"({metrics['avg_pkg_W']:.1f} W avg, req phase "
              f"{t_req_end:.1f} s, {state_s}), "
              f"tokens {tokens}, "
              f"MHz {m0[0] or 0:.0f}/{m1[0] or 0:.0f} (cpu0 start/end), "
              f"Tctl {st0.get('tctl_c')}->{st1.get('tctl_c')} C, "
              f"gov {st0.get('governor')}")

    ok = [r for r in results if r["tok_ok"] and r["capped"]]
    out = {"threads": args.threads, "results": results,
           "model": "gemma-3-1b-it-Q4_K_M.gguf",
           "model_sha256": "8ccc5cd1f1b3602548715ae25a66ed73fd5dc68a210412eea643eb20eb75a135",
           "llama_cpp": "1.1.1-1 build 1579b02545",
           "flags": f"-t {args.threads} --parallel 1 -c 8192 --temp 0.0"}
    (sdir / "cpu_baseline.json").write_text(json.dumps(out, indent=1))
    if ok:
        per_task = [r["pkg_mJ"] / N_REQ / 1e3 for r in ok]      # J
        per_tok = [r["pkg_mJ"] / 1e3 / sum(r["tokens"]) for r in ok]  # J/tok
        wall = [r["t_req_end_s"] / N_REQ for r in ok]
        print(f"energy/task: median {statistics.median(per_task):.1f} J "
              f"(min-max {min(per_task):.1f}-{max(per_task):.1f}); "
              f"energy/token: median {statistics.median(per_tok)*1000:.0f} mJ; "
              f"wall/task: median {statistics.median(wall):.1f} s")
    else:
        print("no capped trials with usage -> non-comparable")


if __name__ == "__main__":
    main()
