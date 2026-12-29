#!/usr/bin/env python3
"""bench_lowbit.py — D2 low-bit transcode vs NPU-idle capture harness.

Authority: docs/BACKLOG.md §D2 (amended protocol), benchmarks/PROTOCOL-COMPARISON.md.

What it does:
- reads the stock FLM catalog and records the candidate/contrast model
  metadata (including the Inkling-2 DFlash2 speculative-drafter package),
- records host RAM/swap/disk headroom and applies a pre-registered
  headroom gate BEFORE any trace capture,
- optionally verifies the model loads on the installed FLM runtime and
  records the load-time RAM footprint (RSS, swap, MemAvailable, PSI),
- if headroom is comfortable: runs decode and prefill workloads (1
  discarded warmup + N measured trials per cell) under xdna-trace record,
  with >=4 Hz host covariates aligned to the trace clock, and a same-session
  qwen3.5-4b Q4_K contrast arm under the identical harness,
- analyzes every capture: NPU idle fraction, submit->device split,
  jobs/token, and the pre-registered interpretation rules per window.

If the headroom gate fails (the D2 subject is larger than this host can
hold), the script records the numbers and stops BEFORE tracing. That is a
finding, not a failure, and exits 0.

Standalone FLM serves no lemond journal, so the workload helper writes
client-side request-boundary lines in the existing correlate journal
envelope (lemonade_journal.LINE_RE) into a per-trial journal.txt. That is
the only adapter; correlate/report themselves are used unchanged.

Run under sudo like bench_matrix.py (record needs root; its workload runs
privilege-dropped, and outdir is chowned to the sudo user).

--dry-run writes catalog/preflight metadata and the plan only; skips the
server, load check, and all NPU work.
"""
import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

_BENCH = Path(__file__).resolve().parent
_ROOT = _BENCH.parent
sys.path.insert(0, str(_ROOT / "src"))

from xdna_trace import correlate, power, record, report  # noqa: E402
from xdna_trace.cli import build_parser  # noqa: E402


def _user_home():
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user and sudo_user != "root":
        try:
            import pwd
            return Path(pwd.getpwnam(sudo_user).pw_dir)
        except KeyError:
            pass
    return Path.home()


USER_HOME = _user_home()
FLM_BIN = USER_HOME / ".cache/lemonade/bin/flm/npu/flm"
FLM_CATALOG = FLM_BIN.parent / "model_list.json"
FLM_VERSION_FILE = FLM_BIN.parent / "version.txt"
MODELS_DIR = USER_HOME / ".config/flm/models"
PORT = 13305
ENDPOINT = f"http://127.0.0.1:{PORT}/v1/chat/completions"
MODELS_ENDPOINT = f"http://127.0.0.1:{PORT}/v1/models"

MODELS = {
    "inkling-2": {
        "role": "subject",
        "tag": "inkling-2:mini",
        "slug": "inkling2",
    },
    "qwen3.5-4b": {
        "role": "contrast",
        "tag": "qwen3.5:4b",
        "slug": "qwen35-4b",
    },
}
DFLASH_TAG = "inkling-2-dflash2:mini"

DEFAULT_TRIALS = 3
DEFAULT_WARMUP = 1
COV_INTERVAL_S = 0.2  # 5 Hz >= 4 Hz requirement
IDLE_FRACTION_BUSY = 0.05  # <=5% idle => continuously busy / device-bound
SAT_CPU_PCT = 90.0
SAT_CPU_SAMPLE_FRAC = 0.20
LOW_CPU_MEAN_MAX_CORE_PCT = 50.0
PSI_PRESSURE_AVG10 = 1.0  # % stall threshold on any PSI resource during idle
HEADROOM_AVAIL_FRAC = 0.80
HEADROOM_RESERVE_GIB = 1.0
LOAD_GUARD_MIN_AVAIL_MIB = 384.0
LOAD_GUARD_PSI_MEM_FULL_AVG10 = 5.0
LOAD_GUARD_MIN_SWAPFREE_MIB = 500.0

WORKLOADS = {
    "decode": {
        "prompt": "Explain the difference between a mutex and a semaphore.",
        "max_tokens": 128,
    },
    "prefill": {
        "prompt": ("Explain the difference between a mutex and a semaphore." * 16),
        "max_tokens": 64,
    },
}


def _utc_date():
    return datetime.now(timezone.utc).strftime("%Y%m%d")


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def _write_json(path, obj):
    Path(path).write_text(json.dumps(obj, indent=1) + "\n")


def _gib(n):
    return round(float(n) / (1024.0 ** 3), 3) if n is not None else None


def _mib(n):
    return round(float(n) / (1024.0 ** 2), 3) if n is not None else None


# ---------- preflight metadata / host headroom ----------

def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def flm_version():
    if FLM_VERSION_FILE.exists():
        return FLM_VERSION_FILE.read_text().strip()
    out = subprocess.run([str(FLM_BIN), "version"], capture_output=True,
                         text=True, timeout=30)
    return (out.stdout or out.stderr).strip()


def catalog_entries():
    """Read the stock FLM model_list.json (package names live here)."""
    if not FLM_CATALOG.exists():
        raise RuntimeError(f"FLM catalog not found: {FLM_CATALOG}")
    data = json.loads(FLM_CATALOG.read_text())
    by_tag = {}
    for family, variants in (data.get("models") or {}).items():
        if isinstance(variants, dict):
            for variant, entry in variants.items():
                if isinstance(entry, dict):
                    m = dict(entry)
                    m["model"] = f"{family}:{variant}"
                    m["details"] = dict(m.get("details") or {})
                    m["details"].setdefault("family", family)
                    by_tag[m["model"]] = m
    return by_tag


def read_meminfo():
    vals = {}
    with open("/proc/meminfo") as fh:
        for line in fh:
            if ":" not in line:
                continue
            k, rest = line.split(":", 1)
            parts = rest.strip().split()
            if parts and parts[0].isdigit():
                vals[k] = int(parts[0]) * 1024  # kB -> bytes
    return vals


def host_resources():
    mi = read_meminfo()
    total = mi.get("MemTotal")
    avail = mi.get("MemAvailable")
    swap_total = mi.get("SwapTotal")
    swap_free = mi.get("SwapFree")
    models_du = None
    try:
        models_du = shutil.disk_usage(str(MODELS_DIR))
    except OSError:
        models_du = shutil.disk_usage(str(USER_HOME))
    return {
        "mem_total_bytes": total,
        "mem_total_gib": _gib(total),
        "mem_available_bytes": avail,
        "mem_available_gib": _gib(avail),
        "swap_total_bytes": swap_total,
        "swap_total_gib": _gib(swap_total),
        "swap_free_bytes": swap_free,
        "swap_free_gib": _gib(swap_free),
        "disk_models_path": str(MODELS_DIR),
        "disk_free_gib": _gib(models_du.free),
        "cpu_count": os.cpu_count(),
    }


def model_file_state(entry):
    if not entry:
        return {"package_dir": None, "present_files": [], "missing_files": [],
                "actual_bytes": None, "complete": False}
    package = entry.get("name")
    mdir = MODELS_DIR / package if package else None
    required = list(entry.get("files") or [])
    present, missing, total = [], [], 0
    if mdir and mdir.exists():
        for name in required:
            p = mdir / name
            if p.exists() and p.is_file():
                present.append(name)
                total += p.stat().st_size
            else:
                missing.append(name)
    else:
        missing = list(required)
    return {
        "package_dir": str(mdir) if mdir else None,
        "packages_on_disk": sorted(
            p.name for p in MODELS_DIR.iterdir() if p.is_dir()
        ) if MODELS_DIR.exists() else [],
        "required_files": required,
        "present_files": present,
        "missing_files": missing,
        "actual_bytes": total if present else None,
        "actual_gib": _gib(total) if present else None,
        "complete": bool(required) and not missing,
    }


def headroom_gate(entry, host, file_state):
    footprint = entry.get("footprint") if entry else None
    size_bytes = entry.get("size") if entry else None
    weights_gib = _gib(size_bytes)
    if weights_gib is None and file_state.get("actual_bytes"):
        weights_gib = _gib(file_state["actual_bytes"])
    footprint_gib = float(footprint) if footprint is not None else (
        round((weights_gib or 0.0) + 1.5, 3))
    avail = host.get("mem_available_gib")
    total = host.get("mem_total_gib")
    fits_avail = (avail is not None
                  and footprint_gib <= HEADROOM_AVAIL_FRAC * avail)
    fits_total = (total is not None
                  and footprint_gib <= total - HEADROOM_RESERVE_GIB)
    passed = bool(fits_avail and fits_total)
    return {
        "catalog_footprint_gib": footprint_gib,
        "weights_gib": weights_gib,
        "host_mem_total_gib": total,
        "host_mem_available_gib": avail,
        "host_swap_total_gib": host.get("swap_total_gib"),
        "rule": (
            f"catalog footprint <= {HEADROOM_AVAIL_FRAC:.2f} * "
            f"MemAvailable AND <= MemTotal - {HEADROOM_RESERVE_GIB:.1f} GiB"),
        "fits_available": fits_avail,
        "fits_total": fits_total,
        "passed": passed,
    }


def dflash2_semantics(entries):
    base = entries.get(MODELS["inkling-2"]["tag"])
    df = entries.get(DFLASH_TAG)
    if not df:
        return {"present_in_catalog": False}
    labels = df.get("label") or []
    details = df.get("details") or {}
    files = df.get("files") or []
    footprint_delta = None
    if base and df.get("footprint") is not None and base.get("footprint") is not None:
        footprint_delta = round(float(df["footprint"]) - float(base["footprint"]), 3)
    evidence = {
        "catalog_label_includes_speculative": "speculative" in labels,
        "base_model_field": df.get("base_model"),
        "xclbin_folder": df.get("xclbin_folder"),
        "parameter_size": details.get("parameter_size"),
        "quantization_level": details.get("quantization_level"),
        "files": files,
        "size_gib": _gib(df.get("size")),
        "footprint_gib": df.get("footprint"),
        "footprint_delta_vs_base_gib": footprint_delta,
    }
    is_drafter = bool(
        df.get("base_model") == MODELS["inkling-2"]["tag"]
        and "speculative" in labels
        and any("dflash" in f for f in files)
        and any("draft" in f for f in files)
    )
    return {
        "present_in_catalog": True,
        "kind": "speculative-decoding drafter companion" if is_drafter else "unclassified",
        "is_speculative_drafter_variant": is_drafter,
        "description": (
            "inkling-2-dflash2:mini is a 0.4B DFlash2 speculative-draft "
            "package layered on inkling-2:mini (base_model field + "
            "dflash_weight.q4nx + draft_vocab.txt + 'speculative' label); "
            "it is not a standalone low-bit transcode model and does not "
            "replace the base Q4_K weights."
            if is_drafter else
            "inkling-2-dflash2 metadata did not match the expected "
            "speculative-drafter signature; recorded verbatim."
        ),
        "evidence": evidence,
    }


def build_preflight(entries):
    host = host_resources()
    models = {}
    for key, meta in MODELS.items():
        entry = entries.get(meta["tag"])
        fs = model_file_state(entry)
        models[key] = {
            "role": meta["role"],
            "tag": meta["tag"],
            "catalog_entry": entry,
            "files": fs,
            "headroom": headroom_gate(entry, host, fs),
        }
    return {
        "flm_bin": str(FLM_BIN),
        "flm_version": flm_version(),
        "catalog_path": str(FLM_CATALOG),
        "catalog_sha256": (_sha256_file(FLM_CATALOG)
                           if FLM_CATALOG.exists() else None),
        "host": host,
        "models": models,
        "dflash2": dflash2_semantics(entries),
    }


# ---------- covariates (>=4 Hz) ----------

def _read_psi():
    out = {}
    for res in ("cpu", "memory", "io"):
        p = Path(f"/proc/pressure/{res}")
        data = {}
        try:
            for line in p.read_text().splitlines():
                parts = line.split()
                if not parts:
                    continue
                kind = parts[0]
                vals = {}
                for kv in parts[1:]:
                    if "=" in kv:
                        k, v = kv.split("=", 1)
                        try:
                            vals[k] = float(v)
                        except ValueError:
                            vals[k] = None
                data[kind] = vals
        except OSError as exc:
            data = {"error": str(exc)}
        out[res] = data
    return out


def _read_vmstat():
    keys = ("pgswapin", "pgswapout", "pswpin", "pswpout")
    vals = {k: None for k in keys}
    try:
        with open("/proc/vmstat") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) == 2 and parts[0] in vals:
                    try:
                        vals[parts[0]] = int(parts[1])
                    except ValueError:
                        pass
    except OSError:
        pass
    return vals


def _read_cpu_ticks():
    """Return list of per-core (total_ticks, idle_ticks) from /proc/stat."""
    cores = []
    try:
        with open("/proc/stat") as fh:
            for line in fh:
                if not re.match(r"^cpu\d+\s", line):
                    continue
                vals = [int(x) for x in line.split()[1:9]]
                # user nice system idle iowait irq softirq steal
                idle = vals[3] + vals[4]
                cores.append((sum(vals), idle))
    except OSError:
        pass
    return cores


class CovariateSampler:
    """Samples /proc/stat deltas, PSI, and vmstat swap counters."""

    def __init__(self, interval=COV_INTERVAL_S):
        self.interval = interval
        self._stop = threading.Event()
        self._thread = None
        self.samples = []
        self._prev_ticks = None

    def _sample(self):
        t0 = time.monotonic_ns()
        cur = _read_cpu_ticks()
        cpu_pct, cpu_delta = [], []
        if self._prev_ticks is not None and len(cur) == len(self._prev_ticks):
            for (pt, pi), (ct, ci) in zip(self._prev_ticks, cur):
                dt = ct - pt
                di = ci - pi
                db = dt - di
                cpu_delta.append([dt, db, di])
                cpu_pct.append(round(100.0 * db / dt, 3) if dt > 0 else 0.0)
        self._prev_ticks = cur
        psi = _read_psi()
        vm = _read_vmstat()
        t1 = time.monotonic_ns()
        self.samples.append({
            "t_mono_ns": (t0 + t1) // 2,
            "wall_utc": _utc_now(),
            "cpu_pct_by_core": cpu_pct,
            "cpu_delta_ticks": cpu_delta,
            "psi": psi,
            "vmstat": vm,
        })

    def _loop(self):
        while not self._stop.is_set():
            self._sample()
            self._stop.wait(self.interval)

    def start(self):
        self._prev_ticks = _read_cpu_ticks()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2 * self.interval + 1)
        return self.samples


def align_samples_to_trace(samples, trace_clock):
    aligned = []
    for s in samples:
        t_trace_us = None
        if trace_clock is not None:
            try:
                t_trace_us = round(
                    power.to_trace_us(s["t_mono_ns"], trace_clock), 3)
            except (ValueError, TypeError):
                t_trace_us = None
        aligned.append({**s, "t_trace_us": t_trace_us})
    return aligned


# ---------- workload helper (runs under record's dropped privileges) ----------

def _journal_line(msg):
    now = datetime.now()
    return (
        f"{now.strftime('%b %d %H:%M:%S')} flmhost lemond[424242]: "
        f"{now.strftime('%Y-%m-%d %H:%M:%S.%f')} [Info] (Server) {msg}\n"
    )


def _write_meta(path, obj):
    Path(path).write_text(json.dumps(obj, indent=1) + "\n")


def execute_request(payload_path, response_path, journal_path, meta_path):
    body = Path(payload_path).read_text()
    req = urllib.request.Request(
        ENDPOINT, data=body.encode(),
        headers={"Content-Type": "application/json"})
    meta = {"payload": str(payload_path), "response": str(response_path),
            "journal": str(journal_path), "error": None, "wall_s": None}
    t0 = time.monotonic()
    with open(journal_path, "a") as jf:
        jf.write(_journal_line("POST /v1/chat/completions - Streaming"))
        jf.flush()
    raw = None
    try:
        with urllib.request.urlopen(req, timeout=1800) as r:
            raw = r.read()
            meta["http_status"] = r.status
        Path(response_path).write_bytes(raw)
        data = json.loads(raw)
        choice = (data.get("choices") or [{}])[0]
        usage = data.get("usage") or {}
        meta["finish_reason"] = choice.get("finish_reason")
        meta["usage"] = usage
        meta["completion_tokens"] = usage.get("completion_tokens")
        meta["prompt_tokens"] = usage.get("prompt_tokens")
        meta["decode_duration_s"] = usage.get("decoding_duration")
        meta["prefill_duration_s"] = usage.get("prefill_duration_ttft")
        meta["prefill_speed_tps"] = usage.get("prefill_speed_tps")
        meta["decode_speed_tps"] = usage.get("decoding_speed_tps")
        content = (choice.get("message") or {}).get("content")
        meta["content_chars"] = len(content) if isinstance(content, str) else None
        with open(journal_path, "a") as jf:
            jf.write(_journal_line("Streaming completed - 200 OK"))
    except Exception as exc:  # noqa: BLE001 — capture failure as data
        err = f"{type(exc).__name__}: {exc}"
        if hasattr(exc, "read"):
            try:
                err += " :: " + exc.read().decode(errors="replace")[:1000]
            except Exception:  # noqa: BLE001
                pass
        meta["error"] = err
        if raw is not None:
            Path(response_path).write_bytes(raw)
    meta["wall_s"] = round(time.monotonic() - t0, 3)
    _write_meta(meta_path, meta)
    return 0 if meta["error"] is None else 1


# ---------- capture / analysis helpers ----------

def _ns(argv):
    return build_parser().parse_args(argv)


def _call(fn, argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = fn(_ns(argv))
    return rc, out.getvalue(), err.getvalue()


def make_payload(model_tag, workload_name, payload_path):
    w = WORKLOADS[workload_name]
    body = {
        "model": model_tag,
        "max_tokens": w["max_tokens"],
        "stream": False,
        "temperature": 0,
        "messages": [{"role": "user", "content": w["prompt"]}],
    }
    Path(payload_path).write_text(json.dumps(body))
    return payload_path


def _interval_union(intervals):
    """Return (merged_intervals, total_us)."""
    if not intervals:
        return [], 0.0
    ordered = sorted(intervals)
    merged = [list(ordered[0])]
    for s, e in ordered[1:]:
        if s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    total = sum(e - s for s, e in merged)
    return [(s, e) for s, e in merged], total


def _clip_intervals(intervals, start, end):
    out = []
    for s, e in intervals:
        cs, ce = max(s, start), min(e, end)
        if ce > cs:
            out.append((cs, ce))
    return out


def _complement_gaps(merged, start, end):
    gaps = []
    cur = start
    for s, e in merged:
        if s > cur:
            gaps.append((cur, s))
        cur = max(cur, e)
    if cur < end:
        gaps.append((cur, end))
    return gaps


def analyze_npu_window(trace, start_us, end_us, completion_tokens,
                       prompt_tokens):
    events = [e for e in trace.get("traceEvents", [])
              if isinstance(e, dict)]
    pairs = report.job_pairs(events)
    raw_intervals = []
    lanes = {}
    for d in pairs:
        if "run" not in d or "end" not in d:
            continue
        s, e = float(d["run"]), float(d["end"])
        if e <= s:
            continue
        raw_intervals.append((s, e))
        lanes.setdefault(d.get("hwctx"), []).append((s, e))
    clipped = _clip_intervals(raw_intervals, start_us, end_us)
    merged, busy_us = _interval_union(clipped)
    win_us = max(0.0, end_us - start_us)
    gaps = _complement_gaps(merged, start_us, end_us)
    idle_us = max(0.0, win_us - busy_us)
    lane_occ = {}
    for lane, ivs in lanes.items():
        c = _clip_intervals(ivs, start_us, end_us)
        _m, busy = _interval_union(c)
        lane_occ[lane] = round(100.0 * busy / win_us, 3) if win_us else 0.0
    jobs = len(pairs)
    return {
        "window_start_us": round(start_us, 3),
        "window_end_us": round(end_us, 3),
        "window_s": round(win_us / 1e6, 4),
        "jobs": jobs,
        "busy_us": round(busy_us, 3),
        "idle_us": round(idle_us, 3),
        "busy_fraction": round(busy_us / win_us, 6) if win_us else None,
        "npu_idle_fraction": round(idle_us / win_us, 6) if win_us else None,
        "idle_gap_count": len(gaps),
        "idle_gaps_us": [[round(a, 3), round(b, 3)] for a, b in gaps],
        "lane_max_occupancy_pct": max(lane_occ.values()) if lane_occ else None,
        "lane_occupancy_pct": lane_occ,
        "jobs_per_token": (round(jobs / completion_tokens, 4)
                           if completion_tokens else None),
        "jobs_per_prompt_token": (round(jobs / prompt_tokens, 4)
                                  if prompt_tokens else None),
    }


def _psi_val(sample, res, kind, field="avg10"):
    return (((sample.get("psi") or {}).get(res) or {}).get(kind) or {}).get(field)


def _cumulative_at(samples, t_us, key):
    """Nearest cumulative vmstat counter value at/around a trace timestamp."""
    if not samples:
        return None
    before = None
    after = None
    for s in samples:
        v = (s.get("vmstat") or {}).get(key)
        if v is None:
            continue
        if s["t_trace_us"] <= t_us:
            before = v
        elif after is None:
            after = v
            break
    if before is not None:
        return before
    return after


def analyze_covariates(samples, npu, window_start_us, window_end_us):
    aligned = [s for s in samples if s.get("t_trace_us") is not None]
    aligned.sort(key=lambda s: s["t_trace_us"])
    in_win = [s for s in aligned
              if window_start_us <= s["t_trace_us"] <= window_end_us]
    gaps = [(a, b) for a, b in npu.get("idle_gaps_us", [])]

    def in_gaps(t):
        return any(a <= t <= b for a, b in gaps)

    idle_samples = [s for s in in_win if in_gaps(s["t_trace_us"])]
    # sampling rate estimate over the window
    rate = None
    if len(in_win) >= 2:
        span_s = (in_win[-1]["t_trace_us"] - in_win[0]["t_trace_us"]) / 1e6
        if span_s > 0:
            rate = round((len(in_win) - 1) / span_s, 3)

    def per_core_stats(subset):
        per_core = {}
        max_per_sample = []
        sat_counts = []
        for s in subset:
            vals = s.get("cpu_pct_by_core") or []
            if not vals:
                continue
            for i, v in enumerate(vals):
                per_core.setdefault(i, []).append(float(v))
            mx = max(float(v) for v in vals)
            max_per_sample.append(mx)
            sat_counts.append(sum(1 for v in vals if float(v) >= SAT_CPU_PCT))
        if not per_core:
            return {
                "n_samples": 0, "per_core_mean_pct": {},
                "mean_of_max_core_pct": None, "max_core_pct": None,
                "frac_samples_with_saturated_core": None,
                "max_saturated_cores_in_sample": 0,
            }
        all_vals = [v for vs in per_core.values() for v in vs]
        return {
            "n_samples": len(max_per_sample),
            "per_core_mean_pct": {
                str(k): round(statistics.mean(v), 3)
                for k, v in sorted(per_core.items())
            },
            "overall_mean_core_pct": round(statistics.mean(all_vals), 3),
            "mean_of_max_core_pct": round(statistics.mean(max_per_sample), 3),
            "max_core_pct": round(max(max_per_sample), 3),
            "frac_samples_with_saturated_core": round(
                sum(1 for c in sat_counts if c > 0) / len(sat_counts), 4),
            "max_saturated_cores_in_sample": max(sat_counts),
        }

    psi_mem_avg10 = []
    psi_io_avg10 = []
    psi_cpu_avg10 = []
    psi_mem_full_avg10 = []
    for s in idle_samples:
        for lst, res, kind in (
                (psi_mem_avg10, "memory", "some"),
                (psi_mem_full_avg10, "memory", "full"),
                (psi_io_avg10, "io", "some"),
                (psi_cpu_avg10, "cpu", "some")):
            v = _psi_val(s, res, kind, "avg10")
            if v is not None:
                lst.append(v)

    # swap-in/out across idle gaps from cumulative /proc/vmstat counters
    swap_sources = {
        "pgswapin": (0.0, False),
        "pgswapout": (0.0, False),
        "pswpin": (0.0, False),
        "pswpout": (0.0, False),
    }
    for key in swap_sources:
        total_delta = 0.0
        found = False
        for a, b in gaps:
            v0 = _cumulative_at(aligned, a, key)
            v1 = _cumulative_at(aligned, b, key)
            if v0 is not None and v1 is not None:
                found = True
                if v1 > v0:
                    total_delta += (v1 - v0)
        swap_sources[key] = (int(total_delta), found)
    swap_in_pages = swap_sources["pgswapin"][0] if swap_sources["pgswapin"][1] else swap_sources["pswpin"][0]
    swap_out_pages = swap_sources["pgswapout"][0] if swap_sources["pgswapout"][1] else swap_sources["pswpout"][0]

    idle_cpu = per_core_stats(idle_samples)
    window_cpu = per_core_stats(in_win)
    max_psi_mem = max(psi_mem_avg10) if psi_mem_avg10 else None
    max_psi_mem_full = max(psi_mem_full_avg10) if psi_mem_full_avg10 else None
    max_psi_io = max(psi_io_avg10) if psi_io_avg10 else None
    max_psi_cpu = max(psi_cpu_avg10) if psi_cpu_avg10 else None

    idle_frac = npu.get("npu_idle_fraction")
    psi_pressure = bool(
        (max_psi_mem is not None and max_psi_mem >= PSI_PRESSURE_AVG10)
        or (max_psi_mem_full is not None
            and max_psi_mem_full >= PSI_PRESSURE_AVG10)
        or (max_psi_io is not None and max_psi_io >= PSI_PRESSURE_AVG10))
    swap_activity = bool(swap_in_pages > 0 or swap_out_pages > 0)

    n_idle = idle_cpu.get("n_samples", 0)
    cpu_sat_fired = bool(
        n_idle > 0
        and idle_cpu.get("frac_samples_with_saturated_core") is not None
        and idle_cpu["frac_samples_with_saturated_core"] >= SAT_CPU_SAMPLE_FRAC
        and (idle_cpu.get("max_core_pct") or 0.0) >= SAT_CPU_PCT)
    low_cpu = bool(
        n_idle > 0
        and idle_cpu.get("mean_of_max_core_pct") is not None
        and idle_cpu["mean_of_max_core_pct"] < LOW_CPU_MEAN_MAX_CORE_PCT
        and not cpu_sat_fired)
    ram_fired = bool(low_cpu and (psi_pressure or swap_activity))
    device_bound_fired = bool(
        idle_frac is not None and idle_frac <= IDLE_FRACTION_BUSY)

    fired = []
    if device_bound_fired:
        fired.append("npu_continuously_busy_device_bound")
    if cpu_sat_fired:
        fired.append("saturated_cpu_core_during_idle_cpu_transcode_supported")
    if ram_fired:
        fired.append("low_cpu_swap_or_psi_during_idle_ram_pressure_confound")
    if not fired:
        if n_idle == 0 and not device_bound_fired:
            fired.append("unadjudicated_no_idle_covariate_samples")
        else:
            fired.append("no_pre_registered_rule_fired")

    return {
        "sampling_rate_hz_in_window": rate,
        "cov_interval_s": COV_INTERVAL_S,
        "samples_in_window": len(in_win),
        "samples_in_idle_gaps": n_idle,
        "window_cpu": window_cpu,
        "idle_cpu": idle_cpu,
        "idle_psi_max_avg10": {
            "cpu_some": max_psi_cpu,
            "memory_some": max_psi_mem,
            "memory_full": max_psi_mem_full,
            "io_some": max_psi_io,
        },
        "idle_swap_delta_pages": {
            "swap_in_pages": swap_in_pages,
            "swap_out_pages": swap_out_pages,
            "sources": {
                k: {"delta": v[0], "present": v[1]}
                for k, v in swap_sources.items()
            },
            "note": (
                "/proc/vmstat on this kernel exposes pswpin/pswpout, not "
                "pgswapin/pgswapout; pgswap* recorded as null when absent"),
        },
        "rule_inputs": {
            "npu_idle_fraction": idle_frac,
            "idle_fraction_busy_threshold": IDLE_FRACTION_BUSY,
            "sat_cpu_pct_threshold": SAT_CPU_PCT,
            "sat_cpu_sample_fraction_threshold": SAT_CPU_SAMPLE_FRAC,
            "low_cpu_mean_max_core_threshold": LOW_CPU_MEAN_MAX_CORE_PCT,
            "psi_pressure_avg10_threshold": PSI_PRESSURE_AVG10,
            "psi_pressure": psi_pressure,
            "swap_activity": swap_activity,
            "low_cpu": low_cpu,
            "cpu_saturated_during_idle": cpu_sat_fired,
        },
        "rules_fired": fired,
        "verdict_labels": {
            "cpu_transcode_supported": cpu_sat_fired,
            "ram_pressure_confound": ram_fired,
            "device_bound": device_bound_fired,
        },
    }


def run_trial(outdir, model_key, workload, trial, payload_path):
    meta = MODELS[model_key]
    tag = f"{meta['slug']}-{workload}-r{trial}"
    prefix = outdir / f"capture-{tag}"
    response_path = outdir / f"response-{tag}.json"
    journal_path = outdir / f"journal-{tag}.txt"
    req_meta_path = outdir / f"request-{tag}.json"
    merged_path = outdir / f"capture-{tag}.correlated.json"
    cov_path = outdir / f"covariates-{tag}.jsonl"
    if journal_path.exists():
        journal_path.unlink()

    child = [sys.executable, str(Path(__file__).resolve()),
             "--execute-request", str(payload_path), str(response_path),
             str(journal_path), str(req_meta_path)]
    argv = ["record", "-o", str(prefix), "--"] + child

    sampler = CovariateSampler(COV_INTERVAL_S)
    sampler.start()
    time.sleep(2 * COV_INTERVAL_S)  # seed a baseline delta before capture
    try:
        rec_rc, rec_out, rec_err = _call(record.main, argv)
    finally:
        raw_samples = sampler.stop()
    row = {
        "model_key": model_key,
        "workload": workload,
        "trial": trial,
        "capture_prefix": str(prefix),
        "trace_json": str(prefix) + ".json",
        "response_json": str(response_path),
        "journal": str(journal_path),
        "covariates_jsonl": str(cov_path),
        "record_rc": rec_rc,
        "record_stderr_tail": rec_err[-1000:] if rec_err else None,
        "status": "failed",
    }
    trace_clock = None
    trace_obj = None
    trace_path = Path(str(prefix) + ".json")
    if trace_path.exists():
        try:
            trace_obj = json.loads(trace_path.read_text())
            trace_clock = trace_obj.get("clock")
        except (OSError, ValueError) as exc:
            row["trace_load_error"] = str(exc)
    aligned = align_samples_to_trace(raw_samples, trace_clock)
    with open(cov_path, "w") as cf:
        for s in aligned:
            cf.write(json.dumps(s) + "\n")
    row["covariate_samples_total"] = len(aligned)

    if req_meta_path.exists():
        req_meta = json.loads(req_meta_path.read_text())
    else:
        req_meta = {"error": f"workload produced no metadata (record rc={rec_rc})",
                    "wall_s": None}
    row["request"] = req_meta
    if rec_rc != 0 or req_meta.get("error") is not None:
        row["error"] = req_meta.get("error") or f"record failed rc={rec_rc}"
        return row

    cor_rc, cor_out, cor_err = _call(
        correlate.main, ["correlate", str(trace_path), "--journal",
                         str(journal_path), "-o", str(merged_path)])
    row["correlate_rc"] = cor_rc
    row["correlate_stdout"] = cor_out.strip()
    row["correlate_stderr"] = cor_err.strip() or None
    corr = None
    if merged_path.exists():
        merged = json.loads(merged_path.read_text())
        corr = merged.get("correlation", {}).get("requests", [])
    row["correlation"] = corr

    rep_args = ["report", str(trace_path), "--json"]
    if merged_path.exists():
        rep_args += ["--correlated", str(merged_path)]
    rep_rc, rep_out, rep_err = _call(report.main, rep_args)
    report_json = None
    if rep_rc == 0:
        try:
            start = rep_out.find("{")
            report_json, _ = json.JSONDecoder().raw_decode(rep_out[start:])
        except ValueError:
            report_json = None
    row["report_rc"] = rep_rc
    row["report_stderr"] = rep_err.strip() or None
    row["report"] = report_json

    if trace_obj is None or report_json is None:
        row["status"] = "failed"
        row["error"] = "trace/report missing or unparseable"
        return row

    events = trace_obj.get("traceEvents") or []
    ev_ts = [float(e["ts"]) for e in events
             if isinstance(e, dict) and isinstance(e.get("ts"), (int, float))]
    trace_start_us = min(ev_ts) if ev_ts else None
    trace_end_us = max(ev_ts) if ev_ts else None
    completion = req_meta.get("completion_tokens")
    prompt = req_meta.get("prompt_tokens")

    if trace_start_us is not None and trace_end_us is not None:
        row["npu_trace_window"] = analyze_npu_window(
            trace_obj, trace_start_us, trace_end_us, completion, prompt)
        row["covariates_trace_window"] = analyze_covariates(
            aligned, row["npu_trace_window"], trace_start_us, trace_end_us)

    req_window = None
    if corr:
        r0 = corr[0]
        if r0.get("start_ns") is not None and r0.get("end_ns") is not None:
            if trace_clock is not None:
                rs = power.to_trace_us(r0["start_ns"], trace_clock)
                re_ = power.to_trace_us(r0["end_ns"], trace_clock)
            else:
                rs = r0["start_ns"] / 1000.0
                re_ = r0["end_ns"] / 1000.0
            req_window = (rs, re_)
    if req_window is None and trace_start_us is not None:
        req_window = (trace_start_us, trace_end_us)
    if req_window is not None:
        row["npu_request_window"] = analyze_npu_window(
            trace_obj, req_window[0], req_window[1], completion, prompt)
        row["covariates_request_window"] = analyze_covariates(
            aligned, row["npu_request_window"], req_window[0], req_window[1])

    row["status"] = "ok" if (cor_rc == 0 and rep_rc == 0) else "failed"
    if row["status"] != "ok":
        row["error"] = "correlate or report failed"
    return row


# ---------- server lifecycle / load check ----------

def port_open(port=PORT):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def other_flm_processes():
    found = []
    mypid = os.getpid()
    for ent in Path("/proc").iterdir():
        if not ent.name.isdigit() or int(ent.name) == mypid:
            continue
        try:
            exe = os.path.basename(os.readlink(ent / "exe"))
        except OSError:
            continue
        if exe in ("flm", "flm-real") or "lemond" in exe:
            try:
                cmd = (ent / "cmdline").read_bytes().replace(
                    b"\x00", b" ").decode(errors="replace").strip()
            except OSError:
                cmd = ""
            found.append({"pid": int(ent.name), "exe": exe, "cmdline": cmd})
    return found


def _proc_status(pid):
    out = {}
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                out[k.strip()] = v.strip()
    except OSError:
        pass
    return out


def _kb_to_mib(text):
    if not text:
        return None
    try:
        return round(int(text.split()[0]) / 1024.0, 3)
    except (ValueError, IndexError):
        return None


def start_server(outdir, model_key, load_timeout=120.0, guard=True):
    meta = MODELS[model_key]
    entry = meta.get("entry")
    package = (entry or {}).get("name") or meta.get("package")
    tag = meta["tag"]
    if port_open():
        raise RuntimeError(f"port {PORT} already listening — another server is running")
    others = other_flm_processes()
    if others:
        raise RuntimeError(f"other FLM/lemond process(es) running: {others}")
    if not FLM_BIN.exists():
        raise RuntimeError(f"FLM binary not found: {FLM_BIN}")
    if entry and entry.get("files"):
        mdir = MODELS_DIR / package
        missing = [n for n in entry["files"] if not (mdir / n).exists()]
        if missing:
            raise RuntimeError(
                f"installed model incomplete in {mdir}: missing {missing} "
                "(run flm pull before capture; refusing auto-download)")

    log_path = outdir / f"server-{meta['slug']}.log"
    load_jsonl = outdir / f"load-check-{meta['slug']}.jsonl"
    popen_kw = {}
    if os.geteuid() == 0 and "SUDO_UID" in os.environ:
        popen_kw["user"] = int(os.environ["SUDO_UID"])
        popen_kw["group"] = int(os.environ.get("SUDO_GID",
                                               os.environ["SUDO_UID"]))
    env = dict(os.environ)
    env["HOME"] = str(USER_HOME)
    log_fh = open(log_path, "w")
    proc = subprocess.Popen(
        [str(FLM_BIN), "serve", tag, "-p", str(PORT)],
        stdout=log_fh, stderr=subprocess.STDOUT,
        start_new_session=True, cwd=str(outdir), env=env, **popen_kw)

    stats = {
        "ok": False, "tag": tag, "package": package,
        "load_log": str(log_path), "load_samples_jsonl": str(load_jsonl),
        "started_utc": _utc_now(), "load_timeout_s": load_timeout,
        "peak_rss_mib": None, "peak_vmswap_mib": None,
        "min_memavail_mib": None, "min_swapfree_mib": None,
        "max_psi_memory_some_avg10": None,
        "max_psi_memory_full_avg10": None,
        "max_psi_io_some_avg10": None,
        "guard_tripped": False, "duration_s": None,
        "guard_thresholds": {
            "min_memavail_mib": LOAD_GUARD_MIN_AVAIL_MIB,
            "psi_memory_full_avg10": LOAD_GUARD_PSI_MEM_FULL_AVG10,
            "min_swapfree_mib": LOAD_GUARD_MIN_SWAPFREE_MIB,
        },
        "error": None,
    }
    t0 = time.monotonic()
    lf = open(load_jsonl, "w")
    try:
        deadline = t0 + load_timeout
        models = None
        while time.monotonic() < deadline:
            t = time.monotonic()
            if proc.poll() is not None:
                log_fh.flush()
                tail = log_path.read_text(errors="replace")[-3000:]
                raise RuntimeError(
                    f"FLM server exited rc={proc.returncode} during load:\n{tail}")
            st = _proc_status(proc.pid)
            rss = _kb_to_mib(st.get("VmRSS"))
            vsw = _kb_to_mib(st.get("VmSwap"))
            mi = read_meminfo()
            avail_mib = _mib(mi.get("MemAvailable"))
            swapfree_mib = _mib(mi.get("SwapFree"))
            psi = _read_psi()
            mem_some = _psi_val({"psi": psi}, "memory", "some", "avg10")
            mem_full = _psi_val({"psi": psi}, "memory", "full", "avg10")
            io_some = _psi_val({"psi": psi}, "io", "some", "avg10")
            sample = {
                "t_mono_ns": time.monotonic_ns(),
                "elapsed_s": round(t - t0, 3),
                "pid": proc.pid,
                "rss_mib": rss,
                "vmswap_mib": vsw,
                "mem_available_mib": avail_mib,
                "swap_free_mib": swapfree_mib,
                "psi_memory_some_avg10": mem_some,
                "psi_memory_full_avg10": mem_full,
                "psi_io_some_avg10": io_some,
            }
            lf.write(json.dumps(sample) + "\n")
            lf.flush()
            for key, val, is_max in (
                    ("peak_rss_mib", rss, True),
                    ("peak_vmswap_mib", vsw, True),
                    ("min_memavail_mib", avail_mib, False),
                    ("min_swapfree_mib", swapfree_mib, False),
                    ("max_psi_memory_some_avg10", mem_some, True),
                    ("max_psi_memory_full_avg10", mem_full, True),
                    ("max_psi_io_some_avg10", io_some, True)):
                if val is None:
                    continue
                cur = stats.get(key)
                if cur is None or (val > cur if is_max else val < cur):
                    stats[key] = round(val, 3)
            if guard:
                pressure_trip = (
                    (avail_mib is not None
                     and avail_mib < LOAD_GUARD_MIN_AVAIL_MIB)
                    or (mem_full is not None
                        and mem_full >= LOAD_GUARD_PSI_MEM_FULL_AVG10)
                    or (swapfree_mib is not None
                        and swapfree_mib < LOAD_GUARD_MIN_SWAPFREE_MIB))
                if pressure_trip:
                    stats["guard_tripped"] = True
                    stats["error"] = (
                        "load guard tripped: host memory headroom exhausted "
                        f"(MemAvailable={avail_mib} MiB, "
                        f"PSI memory full avg10={mem_full}, "
                        f"SwapFree={swapfree_mib} MiB)")
                    raise RuntimeError(stats["error"])
            if port_open():
                try:
                    with urllib.request.urlopen(
                            MODELS_ENDPOINT, timeout=2) as r:
                        models = json.loads(r.read())
                except Exception:  # noqa: BLE001
                    models = None
                if models is not None:
                    ids = {m.get("id") for m in models.get("data", [])
                           if isinstance(m, dict)}
                    log_text = log_path.read_text(errors="replace")
                    if tag in ids and package in log_text and "Model loaded" in log_text:
                        stats["ok"] = True
                        stats["pid"] = proc.pid
                        stats["models_listed"] = True
                        break
                    models = None
            time.sleep(COV_INTERVAL_S)
        if not stats["ok"]:
            raise RuntimeError(
                f"FLM server did not load {tag} within {load_timeout}s "
                f"(peak_rss_mib={stats['peak_rss_mib']}, "
                f"min_memavail_mib={stats['min_memavail_mib']})")
    except Exception as exc:  # noqa: BLE001
        stats["error"] = stats["error"] or f"{type(exc).__name__}: {exc}"
        stats["duration_s"] = round(time.monotonic() - t0, 3)
        stats["ok"] = False
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass
        log_fh.close()
        lf.close()
        return None, None, stats
    stats["duration_s"] = round(time.monotonic() - t0, 3)
    return proc, log_fh, stats


def stop_server(proc, log_fh):
    info = {"running_before_stop": bool(proc and proc.poll() is None)}
    if proc is not None and proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait(timeout=10)
            info["forced_kill"] = True
    if log_fh is not None:
        log_fh.close()
    deadline = time.monotonic() + 10
    while port_open() and time.monotonic() < deadline:
        time.sleep(0.25)
    info["port_closed"] = not port_open()
    info["leftover_flm_processes"] = other_flm_processes()
    return info


# ---------- aggregation ----------

def _stat(vals):
    vals = [float(v) for v in vals if isinstance(v, (int, float))]
    if not vals:
        return None
    return {"median": round(statistics.median(vals), 4),
            "min": round(min(vals), 4), "max": round(max(vals), 4),
            "n": len(vals)}


def _collect_paths(rows, path):
    vals = []
    for r in rows:
        cur = r
        ok = True
        for k in path:
            if not isinstance(cur, dict) or k not in cur:
                ok = False
                break
            cur = cur[k]
        if ok and isinstance(cur, (int, float)):
            vals.append(cur)
    return vals


def aggregate_cell(trials, warmup_trials):
    measured = [t for t in trials if t.get("status") == "ok"]
    out = {
        "trials_total": len(trials),
        "trials_ok": len(measured),
        "warmup_trials": len(warmup_trials),
        "request_wall_s": _stat(_collect_paths(measured, ["request", "wall_s"])),
        "completion_tokens": _stat(
            _collect_paths(measured, ["request", "completion_tokens"])),
        "prompt_tokens": _stat(
            _collect_paths(measured, ["request", "prompt_tokens"])),
        "prefill_duration_s": _stat(
            _collect_paths(measured, ["request", "prefill_duration_s"])),
        "decode_duration_s": _stat(
            _collect_paths(measured, ["request", "decode_duration_s"])),
        "prefill_speed_tps": _stat(
            _collect_paths(measured, ["request", "prefill_speed_tps"])),
        "decode_speed_tps": _stat(
            _collect_paths(measured, ["request", "decode_speed_tps"])),
        "jobs_total": _stat(_collect_paths(measured, ["report", "jobs"])),
        "busy_pct_report": _stat(
            _collect_paths(measured, ["report", "busy_pct"])),
        "submit_p50_ms": _stat(
            _collect_paths(measured, ["report", "split", "submit_ms", "p50"])),
        "device_p50_ms": _stat(
            _collect_paths(measured, ["report", "split", "device_ms", "p50"])),
        "device_p95_ms": _stat(
            _collect_paths(measured, ["report", "split", "device_ms", "p95"])),
        "npu_idle_fraction_request": _stat(
            _collect_paths(measured,
                           ["npu_request_window", "npu_idle_fraction"])),
        "npu_idle_fraction_trace": _stat(
            _collect_paths(measured,
                           ["npu_trace_window", "npu_idle_fraction"])),
        "jobs_per_token_request": _stat(
            _collect_paths(measured,
                           ["npu_request_window", "jobs_per_token"])),
        "covariate_rate_hz": _stat(
            _collect_paths(measured,
                           ["covariates_request_window",
                            "sampling_rate_hz_in_window"])),
        "rules_fired_by_trial": [
            {
                "trial": t.get("trial"),
                "request_window": (t.get("covariates_request_window") or {}
                                   ).get("rules_fired"),
                "trace_window": (t.get("covariates_trace_window") or {}
                                 ).get("rules_fired"),
                "verdict_labels_request": (t.get("covariates_request_window") or {}
                                           ).get("verdict_labels"),
            }
            for t in measured
        ],
        "trials": trials,
        "warmup_trials_detail": warmup_trials,
    }
    return out


# ---------- main ----------

def main(argv=None):
    global COV_INTERVAL_S
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--outdir", default=None)
    p.add_argument("--models", nargs="+", default=list(MODELS),
                   choices=list(MODELS))
    p.add_argument("--trials", type=int, default=DEFAULT_TRIALS)
    p.add_argument("--warmup", type=int, default=DEFAULT_WARMUP)
    p.add_argument("--cov-interval", type=float, default=COV_INTERVAL_S)
    p.add_argument("--load-timeout", type=float, default=120.0)
    p.add_argument("--skip-load-check", action="store_true")
    p.add_argument("--dry-run", action="store_true",
                   help="preflight metadata + plan only; no server/NPU")
    args = p.parse_args(argv)
    COV_INTERVAL_S = args.cov_interval

    outdir = (Path(args.outdir) if args.outdir else
              _ROOT / "runs" / f"d2-lowbit-{_utc_date()}-inkling")
    outdir.mkdir(parents=True, exist_ok=True)
    if os.geteuid() == 0:
        uid = int(os.environ.get("SUDO_UID", 0))
        gid = int(os.environ.get("SUDO_GID", 0))
        if uid or gid:
            os.chown(outdir, uid, gid)

    entries = catalog_entries()
    for key, meta in MODELS.items():
        meta["entry"] = entries.get(meta["tag"])
    preflight = build_preflight(entries)

    summary = {
        "kind": "d2-lowbit-capture",
        "generated_utc": _utc_now(),
        "mode": "dry-run" if args.dry_run else "capture",
        "authority": "docs/BACKLOG.md §D2 (amended protocol)",
        "endpoint": ENDPOINT,
        "outdir": str(outdir),
        "trials_per_cell": args.trials,
        "warmup_per_cell": args.warmup,
        "covariate_interval_s": COV_INTERVAL_S,
        "journal_adapter_note": (
            "standalone FLM has no lemond journal; workload helper writes "
            "client-side request start/end lines in the existing correlate "
            "lemonade_journal format"),
        "preflight": preflight,
        "workloads": {
            k: {"max_tokens": v["max_tokens"],
                "prompt_chars": len(v["prompt"]),
                "prompt_preview": v["prompt"][:120]}
            for k, v in WORKLOADS.items()
        },
        "status": "dry-run" if args.dry_run else "running",
        "models": {
            key: {
                "role": MODELS[key]["role"],
                "tag": MODELS[key]["tag"],
                "load": None,
                "cells": {},
                "stopped_before_tracing": None,
            }
            for key in args.models
        },
    }
    summary_path = outdir / "summary.json"
    _write_json(summary_path, summary)
    if args.dry_run:
        print(f"dry-run: wrote preflight/plan to {summary_path}")
        return 0

    if os.geteuid() != 0:
        summary["status"] = "no-root"
        summary["error"] = "record requires root; run under sudo"
        _write_json(summary_path, summary)
        print("error: run under sudo (record requires root)", file=sys.stderr)
        return 1

    stop_after_subject = False
    exit_code = 0
    try:
        for model_key in args.models:
            msum = summary["models"][model_key]
            meta = MODELS[model_key]
            if stop_after_subject:
                msum["stopped_before_tracing"] = (
                    "not run: subject headroom/load gate stopped D2 "
                    "before tracing")
                _write_json(summary_path, summary)
                continue

            if args.skip_load_check:
                proc, log_fh, load_stats = None, None, {"skipped": True}
            else:
                proc, log_fh, load_stats = start_server(
                    outdir, model_key, load_timeout=args.load_timeout,
                    guard=True)
            msum["load"] = load_stats
            _write_json(summary_path, summary)

            gate = preflight["models"][model_key]["headroom"]
            if not load_stats.get("ok"):
                # Headroom gate is the pre-registered reason to stop; a
                # load failure with a failing gate is still the finding.
                if model_key == "inkling-2":
                    msum["stopped_before_tracing"] = (
                        "load check failed and headroom gate failed: "
                        + (load_stats.get("error") or "unknown"))
                    summary["status"] = "stopped-preflight"
                    summary["stop_reason"] = (
                        "D2 subject exceeds comfortable RAM headroom; load "
                        "check did not complete and no trace captures / "
                        "contrast arm were run (finding, not failure)")
                    stop_after_subject = True
                else:
                    summary["status"] = "failed"
                    summary["error"] = (
                        f"{model_key} load failed: {load_stats.get('error')}")
                    exit_code = 1
                _write_json(summary_path, summary)
                if proc is not None:
                    stop_server(proc, log_fh)
                continue

            if not gate["passed"]:
                msum["stopped_before_tracing"] = (
                    "headroom gate failed after load: model footprint "
                    f"{gate['catalog_footprint_gib']} GiB vs host "
                    f"MemAvailable {gate['host_mem_available_gib']} GiB / "
                    f"MemTotal {gate['host_mem_total_gib']} GiB")
                summary["status"] = "stopped-preflight"
                summary["stop_reason"] = (
                    "D2 subject exceeds comfortable RAM headroom; no trace "
                    "captures and no contrast arm were run (finding, not "
                    "failure)")
                stop_after_subject = True
                _write_json(summary_path, summary)
                msum["server_shutdown"] = stop_server(proc, log_fh)
                _write_json(summary_path, summary)
                continue

            # Headroom passed: capture decode + prefill cells.
            payload_dir = outdir / "payloads"
            payload_dir.mkdir(exist_ok=True)
            abort = False
            for workload in ("decode", "prefill"):
                payload = make_payload(
                    meta["tag"], workload,
                    payload_dir / f"payload-{meta['slug']}-{workload}.json")
                warmups, trials = [], []
                for w in range(1, args.warmup + 1):
                    row = run_trial(outdir, model_key, workload, -w, payload)
                    warmups.append(row)
                    _write_json(summary_path, summary)
                for r in range(1, args.trials + 1):
                    tag = f"{meta['slug']}-{workload}-r{r}"
                    print(f"capture {tag} ...", flush=True)
                    row = run_trial(outdir, model_key, workload, r, payload)
                    trials.append(row)
                    msum["cells"][workload] = aggregate_cell(trials, warmups)
                    _write_json(summary_path, summary)
                    idle = ((row.get("npu_request_window") or {})
                            .get("npu_idle_fraction"))
                    rules = ((row.get("covariates_request_window") or {})
                             .get("rules_fired"))
                    print(f"  {tag}: {row['status']} idle={idle} rules={rules}")
                    if row["status"] != "ok":
                        summary["status"] = "failed"
                        summary["error"] = row.get("error") or "trial failed"
                        abort = True
                        break
                if abort:
                    break
            msum["server_shutdown"] = stop_server(proc, log_fh)
            _write_json(summary_path, summary)
            if abort:
                exit_code = 1
                break

        if summary["status"] == "running":
            summary["status"] = "ok"
        summary["generated_utc"] = _utc_now()
        _write_json(summary_path, summary)
    except Exception as exc:  # noqa: BLE001
        summary["status"] = "failed"
        summary["error"] = f"{type(exc).__name__}: {exc}"
        summary["generated_utc"] = _utc_now()
        _write_json(summary_path, summary)
        exit_code = 1
        print(f"error: {exc}", file=sys.stderr)
    finally:
        if os.geteuid() == 0 and os.environ.get("SUDO_UID"):
            uid = int(os.environ["SUDO_UID"])
            gid = int(os.environ.get("SUDO_GID", uid))
            for root_dir, dirs, files in os.walk(outdir):
                for name in dirs + files:
                    try:
                        os.chown(os.path.join(root_dir, name), uid, gid)
                    except OSError:
                        pass
            try:
                os.chown(outdir, uid, gid)
            except OSError:
                pass
        print(f"wrote {summary_path}")
    return exit_code


def _execute_request_cli(argv):
    payload, response, journal, meta = argv[:4]
    return execute_request(payload, response, journal, meta)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--execute-request":
        sys.exit(_execute_request_cli(sys.argv[2:]))
    sys.exit(main())
