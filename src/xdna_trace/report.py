"""xdna-trace report — summary statistics from a Chrome Trace export.

Job pairing rule:
jobs are paired from `xdna_job` instant events keyed by fence
(fence_ctx, fence_seqno); start = phase "job run", end = phase
"signaling fence" (the firmware-response handler entry, emitted BEFORE
dma_fence_signal — not the completion instant). Busy % is strictly
sum(end - start) / trace window from these event pairs — never
median * count. The trace window is last - first timestamp over all
parsed instant events.

debug_point-aware accounting: amdxdna_debug_point events do NOT
alter pair matching — the xdna_job fence keys are authoritative.
debug_point "job pushed" events (ctx "hwctx.<pid>.<id>:<seq>") are
used only for per-process attribution, joined to each pair via
(hwctx, hseq).

Busy % is reported at two granularities:
- aggregate `busy_pct`: sum(end - start) over all job pairs /
  window. With concurrent hwctx lanes jobs overlap, so this is a
  job-time total that can legitimately exceed 100% of the single
  trace window.
- per-lane `busy_pct_by_lane`: for each hwctx lane, the UNION of
  merged (run, end) job intervals / window. Merging overlaps makes
  this a true occupancy fraction, always <= 100%. On the fixture
  hwctx.200001.15 shows 122.2% summed vs 63.2% unioned, because
  run->signaling-fence pairs for one fence stream overlap.

Percentiles are nearest-rank. Exit 0 on data, 1 on unparseable or
empty input.
"""
import glob
import math
import os
import sys

from . import bounds as bounds_mod, jsonio, paths, power as power_mod, spans

BUSY_WINDOW_NOTE = "job run->signaling-fence pairs / window"

# The frame's definitions line (DESIGN.md §FRAME): ONE string, rendered
# into both the text and --json output so note and number cannot
# drift. "Event-derived, NOT FLOPs-vs-peak" is deliberate: the XDNA2
# grid config is not public, so no peak is claimed.
DEFINITIONS_NOTE = (
    "busy = sum(job run->fence) / window (aggregate, lanes overlap); "
    "per-lane = interval-union per hwctx (<=100%); latency = per-job; "
    "percentiles nearest-rank; event-derived, NOT FLOPs-vs-peak"
)
FRAME_VERSION_NOTE = "frame: not recorded (pre-frame capture; xdna-trace < 0.10)"

# CAND-1 split definitions (docs/DESIGN.md §CAND1 §Definitions): ONE
# string rendered into both text and --json from the same dict, same
# rule as FRAME-SPEC's DEFINITIONS_NOTE. The frame's definitions line
# is NOT extended; the split carries its own note where it appears.
SPLIT_DEFINITIONS_NOTE = (
    "submit = job run -> sent to device (attempted submit; unconditional "
    "emission incl. error path, aie2_ctx.c L468); device = sent to device -> "
    "signaling fence (handler entry, BEFORE dma_fence_signal, L232/L237); "
    "no-fence jobs = failed submit OR trace truncation (indistinguishable)"
)

# Input size cap (documented in SECURITY.md); module-level alias is
# inspectable/monkeypatchable by callers/tests.
MAX_JSON_BYTES = jsonio.MAX_JSON_BYTES


def _nearest_rank(sorted_vals, pct):
    # delegates to the shared spans.nearest_rank — one percentile
    # definition everywhere (report latency and power clock stats)
    return spans.nearest_rank(sorted_vals, pct)


def _union_duration_us(intervals):
    """Total time covered by possibly-overlapping (start, end) us
    intervals — the merged/union length, not the sum."""
    if not intervals:
        return 0.0
    total = 0.0
    cur_s, cur_e = min(intervals)
    for s, e in sorted(intervals):
        if s <= cur_e:
            cur_e = max(cur_e, e)
        else:
            total += cur_e - cur_s
            cur_s, cur_e = s, e
    return total + cur_e - cur_s


def _job_groups(events):
    """Fence-keyed grouping shared by job_pairs() and the CAND-1 split
    in summarize() — one definition of the pairing rule, never forked:
    xdna_job instant events keyed by (fence_ctx, fence_seqno);
    run = phase "job run", end = phase "signaling fence", and for
    CAND-1 sent_ts = phase "sent to device" (attempted submit)."""
    jobs = {}
    for e in events:
        if e["name"] != "xdna_job":
            continue
        a = e["args"]
        if "fence_ctx" not in a:
            continue
        key = (a["fence_ctx"], a["fence_seqno"])
        d = jobs.setdefault(key, {})
        if a["phase"] == "job run":
            d.update(run=e["ts"], hwctx=a.get("hwctx"), hseq=a.get("hseq"),
                     op=a.get("op"), args=a)
        elif a["phase"] == "signaling fence":
            d["end"] = e["ts"]
        elif a["phase"] == "sent to device":
            # CAND-1: additive key; phases.py ignores unknown keys
            d["sent_ts"] = e["ts"]
    return jobs


def _complete_pairs(groups):
    return [d for d in groups.values() if "run" in d and "end" in d]


def job_pairs(events):
    """Fence pairing shared by summarize() and phases.py (E4) — one
    definition of the rule everywhere, never a fork: xdna_job instant
    events keyed by (fence_ctx, fence_seqno); run = phase "job run",
    end = phase "signaling fence". Pairs carry op for the E4
    cycle-purity check and sent_ts (CAND-1) when a "sent to device"
    phase exists for the same fence key; default summarize output is
    unchanged apart from the additive split section."""
    return _complete_pairs(_job_groups(events))


def dequeued_job_records(trace):
    """Per-job de-queued execution records (CAND2 amendment v1.1 item 2).

    Uses the SAME fence-keyed grouping (`_job_groups`) as the CAND-1
    split — one definition, never forked.  Per hwctx lane, jobs are
    ordered by submission (sent_ts) and execution time is
    end_i - max(sent_i, end_prev_same_lane); clamped at 0 for a wholly
    contained job and prev_end is the lane's running max end.  Returns
    dicts with run/sent_ts/end (us), hwctx, and dequeued_ms.
    """
    events = [e for e in trace.get("traceEvents", [])
              if isinstance(e, dict) and e.get("ph") == "i"]
    groups = _job_groups(events)
    by_lane = {}
    for d in groups.values():
        if "run" in d and "end" in d and "sent_ts" in d:
            by_lane.setdefault(d.get("hwctx"), []).append(d)
    records = []
    for lane, jobs in by_lane.items():
        jobs_sorted = sorted(
            jobs, key=lambda d: (d["sent_ts"], d["run"],
                                 d.get("hseq", 0)))
        prev_end = None
        for d in jobs_sorted:
            start = d["sent_ts"] if prev_end is None else max(
                d["sent_ts"], prev_end)
            exec_us = d["end"] - start
            if exec_us < 0:
                exec_us = 0.0
            records.append({
                "run": d["run"],
                "sent_ts": d["sent_ts"],
                "end": d["end"],
                "hwctx": lane,
                "hseq": d.get("hseq"),
                "dequeued_ms": exec_us / 1000.0,
            })
            prev_end = d["end"] if prev_end is None else max(
                prev_end, d["end"])
    return records


def device_bracket_durations_ms(trace):
    """De-queued per-job execution durations in ms (the ONLY duration
    used for CAND-2 clustering/per-band detail since amendment v1.1)."""
    return [r["dequeued_ms"] for r in dequeued_job_records(trace)]


def request_decode_telemetry(correlation):
    """Per-capture FLM decode telemetry (CAND-2 amendment v1.2).

    Returns (decode_total_ms, note).  decode_total_ms is set ONLY when
    every correlated request carries a valid decode_duration_s; any
    missing/invalid request downgrades the whole capture (per-capture,
    not per-request) and returns a note naming the missing requests."""
    reqs = correlation.get("requests", []) if correlation else []
    if not reqs:
        return None, "no correlated requests with decode telemetry"
    missing = []
    total_s = 0.0
    for r in reqs:
        v = r.get("decode_duration_s") if isinstance(r, dict) else None
        if (isinstance(v, bool) or not isinstance(v, (int, float))
                or not math.isfinite(v) or v <= 0):
            rid = r.get("request_id", "?") if isinstance(r, dict) else "?"
            missing.append(str(rid))
        else:
            total_s += float(v)
    if missing:
        return None, (
            "telemetry incomplete — missing decode_duration_s for "
            + ", ".join(missing) + "; using de-queued device time")
    if not math.isfinite(total_s) or total_s <= 0:
        return None, (
            "telemetry invalid — decode_duration_s total not positive; "
            "using de-queued device time")
    return total_s * 1000.0, None


def bound_capture_context(trace, correlation, clks, sidecar_present,
                          phases=False):
    """De-queued records + correlated device time + structural/serialization
    context for the CAND-2 Bound section (amendment v1.1)."""
    records = dequeued_job_records(trace)
    spans = []
    if correlation is not None:
        for r in correlation.get("requests", []):
            if "start_ns" in r and "end_ns" in r:
                spans.append((r["start_ns"] / 1000.0,
                              r["end_ns"] / 1000.0))
    attributed = records
    if spans and records:
        filtered = [
            r for r in records
            if any(s0 <= r["run"] and r["end"] <= s1 for s0, s1 in spans)
        ]
        if filtered:
            attributed = filtered
    device_time_ms = None
    if correlation is not None and attributed:
        device_time_ms = sum(r["dequeued_ms"] for r in attributed)
    lanes = {}
    for r in attributed:
        lanes.setdefault(r["hwctx"], []).append(r)
    dominant_lane = None
    decode_jobs = None
    if lanes:
        dominant_lane = max(lanes, key=lambda lane: len(lanes[lane]))
        decode_jobs = len(lanes[dominant_lane])
    serialization = None
    lane_order = ([dominant_lane] if dominant_lane in lanes else []) + [
        lane for lane in lanes if lane != dominant_lane
    ]
    for lane in lane_order:
        jobs = sorted(lanes[lane], key=lambda r: r["sent_ts"])
        res = bounds_mod.detect_cycle_structure([
            {"sent_ms": r["sent_ts"] / 1000.0, "end_ms": r["end"] / 1000.0}
            for r in jobs
        ])
        if res is not None:
            serialization = res
            serialization["lane"] = lane
            break
    events = [e for e in trace.get("traceEvents", [])
              if isinstance(e, dict) and e.get("ph") == "i"]
    counts = {}
    for e in events:
        name = e.get("name")
        counts[name] = counts.get(name, 0) + 1
    capture = {
        "sidecar_present": bool(sidecar_present),
        "clock_samples": len(clks) if clks else 0,
        "mbox_events": {
            name: counts.get(name, 0)
            for name in ("mbox_set_tail", "mbox_set_head",
                         "mbox_rx_worker", "mbox_irq_handle")
        },
        "correlated_window": bool(spans),
        "debug_points": counts.get("amdxdna_debug_point", 0),
        "phases": bool(phases),
    }
    return {
        "records": records,
        "device_time_ms": device_time_ms,
        "decode_jobs": decode_jobs,
        "dominant_decode_lane": dominant_lane,
        "serialization": serialization,
        "capture": capture,
    }


def summarize(trace, samples=None, phases=False, completion_tokens=None,
              decode_span_us=None, request_spans_us=None):
    """Compute the summary dict from a Chrome Trace export dict.

    phases=True (E4) adds the optional "phase_decomposition" section
    (or a "phase_decomposition_note" when the input is degenerate —
    omitted with a note, never invented). Default output (phases off)
    is byte-identical to pre-E4."""
    if not isinstance(trace, dict) or "traceEvents" not in trace:
        raise ValueError("not a Chrome Trace export (missing traceEvents)")
    events = [e for e in trace["traceEvents"]
              if isinstance(e, dict) and e.get("ph") == "i"]
    if not events:
        raise ValueError("no instant events in trace")

    ts_all = [e["ts"] for e in events]
    window_us = max(ts_all) - min(ts_all)

    groups = _job_groups(events)
    pairs = _complete_pairs(groups)

    durations_ms = sorted((d["end"] - d["run"]) / 1000.0 for d in pairs)
    busy_us = sum(d["end"] - d["run"] for d in pairs)

    # per-hwctx-lane busy: merged (union) intervals -> <= 100%
    lane_ivs = {}
    for d in pairs:
        lane_ivs.setdefault(d.get("hwctx"), []).append((d["run"], d["end"]))
    busy_by_lane = [
        {
            "hwctx": hwctx,
            "busy_pct": 100.0 * _union_duration_us(ivs) / window_us
            if window_us
            else 0.0,
            "jobs": len(ivs),
        }
        for hwctx, ivs in lane_ivs.items()
    ]
    busy_by_lane.sort(key=lambda l: -l["busy_pct"])

    irq = sum(1 for e in events if e["name"] == "mbox_irq_handle")

    # per-process attribution via debug_point "job pushed" joins
    pushed_by = {}
    for e in events:
        if e["name"] == "amdxdna_debug_point":
            a = e["args"]
            if a.get("phase") == "job pushed" and a.get("ctx", "").startswith("hwctx."):
                pushed_by[a["ctx"]] = (e["pid"], a.get("comm", str(e["pid"])))

    per_process = {}
    for d in pairs:
        ctx_key = f"{d.get('hwctx')}:{d.get('hseq')}"
        pid, comm = pushed_by.get(ctx_key, (d.get("hwctx"), "unknown"))
        proc = per_process.setdefault(
            comm, {"comm": comm, "pid": pid, "jobs": 0, "hwctx": {}}
        )
        proc["jobs"] += 1
        proc["hwctx"][d.get("hwctx")] = proc["hwctx"].get(d.get("hwctx"), 0) + 1

    # CAND-1: submit vs device time split (docs/DESIGN.md §CAND1). One
    # fence-keyed grouping (`groups` above), pair classes: complete
    # (run+sent+fence), no_fence (run+sent, no fence), anomaly (fence
    # without sent), plus the review-amendment stray classes n_no_run
    # (sent+fence, no run: capture opened mid-job) and n_run_only
    # (run without sent in a sent-bearing trace: dropped event) —
    # counted and disclosed, never attributed time. Old traces with
    # zero sent events omit the section with a disclosed note.
    any_sent = any("sent_ts" in d for d in groups.values())
    split = None
    split_note = None
    if not any_sent:
        split_note = "no sent-to-device events in trace — split unavailable"
    else:
        complete = [
            d for d in groups.values()
            if "run" in d and "end" in d and "sent_ts" in d
        ]
        no_fence = [
            d for d in groups.values()
            if "run" in d and "sent_ts" in d and "end" not in d
        ]
        anomaly = [
            d for d in groups.values()
            if "end" in d and "sent_ts" not in d
        ]
        no_run = [
            d for d in groups.values()
            if "end" in d and "sent_ts" in d and "run" not in d
        ]
        run_only = [
            d for d in groups.values()
            if "run" in d and "sent_ts" not in d and "end" not in d
        ]
        submit_ms = sorted(
            (d["sent_ts"] - d["run"]) / 1000.0 for d in complete)
        device_ms = sorted(
            (d["end"] - d["sent_ts"]) / 1000.0 for d in complete)
        split = {
            "submit_ms": {
                "p50": _nearest_rank(submit_ms, 50),
                "max": submit_ms[-1] if submit_ms else None,
            },
            "device_ms": {
                "p50": _nearest_rank(device_ms, 50),
                "p95": _nearest_rank(device_ms, 95),
                "max": device_ms[-1] if device_ms else None,
            },
            "n_complete": len(complete),
            "n_no_fence": len(no_fence),
            "n_anomaly": len(anomaly),
            "n_no_run": len(no_run),
            "n_run_only": len(run_only),
            "anomaly_note": (
                "fence without sent-to-device — unexpected per driver "
                "source; report this trace" if anomaly else None),
            "definitions": SPLIT_DEFINITIONS_NOTE,
        }

    n = len(pairs)
    summary = {
        "busy_pct": 100.0 * busy_us / window_us if window_us else 0.0,
        "busy_pct_by_lane": busy_by_lane,
        "jobs": n,
        "dispatch_per_s": n / (window_us / 1e6) if window_us else 0.0,
        "latency_ms": {
            "p50": _nearest_rank(durations_ms, 50),
            "p95": _nearest_rank(durations_ms, 95),
            "max": durations_ms[-1] if durations_ms else None,
        },
        "mailbox_irq": irq,
        "irq_per_job": irq / n if n else None,
        "window_s": window_us / 1e6,
        "per_process": sorted(
            per_process.values(), key=lambda p: -p["jobs"]
        ),
    }
    if split is not None:
        summary["split"] = split
    elif split_note is not None:
        summary["split_note"] = split_note
    # v0.6.0: derived energy per job (D3) — omitted entirely when the
    # sidecar is absent or a job window has <2 samples (never invented)
    if samples:
        energies = []
        for d in pairs:
            e = power_mod.energy_mj(samples, d["run"], d["end"])
            if e is not None:
                energies.append(e)
        if energies:
            energies.sort()
            n = len(energies)
            # true median (even counts: mean of the middle pair), not
            # the upper element
            mid = n // 2
            summary["energy_per_job_mj_median"] = (
                energies[mid] if n % 2 else (energies[mid-1] + energies[mid]) / 2)
            # sum of per-job integrations: overlapping hwctx lanes share
            # power, so concurrent jobs double-count it — disclosed, not
            # a device-total
            summary["energy_per_job_sum_mj"] = sum(energies)
            summary["energy_jobs_integrated"] = n
    # E4 (--phases): per-token job-phase decomposition — pure
    # post-processing in phases.py, imported lazily so the default
    # path never loads it
    if phases:
        from . import phases as phases_mod
        section, note = phases_mod.decompose(
            pairs, events, completion_tokens=completion_tokens,
            span_us=decode_span_us, request_spans_us=request_spans_us)
        if section is not None:
            summary["phase_decomposition"] = section
        else:
            summary["phase_decomposition_note"] = note
    return summary


def build_frame(trace, clks, sidecar_present):
    """Assemble the frame disclosure dict (DESIGN.md §FRAME).

    `trace['frame']` is the verbatim record-time capture block (None
    for pre-frame traces — disclosed, never backfilled). `clks` are
    the sidecar's (ts, mhz) samples; the clock line is a HARD part of
    the frame: computed whenever the sidecar yields samples, and its
    absence — no sidecar, or a sidecar with no readable clock samples
    — is stated with the reason, never silently omitted.
    """
    raw = trace.get("frame")
    capture = dict(raw) if isinstance(raw, dict) else None
    stats = power_mod.clock_stats(clks)
    if stats is not None:
        clk_note = None
    elif not sidecar_present:
        clk_note = "no power sidecar for this capture — clock not sampled"
    else:
        clk_note = "power sidecar present but yielded no NPU clock samples"
    return {
        "capture": capture,
        "npu_clk_mhz": stats,
        "npu_clk_note": clk_note,
        "definitions": DEFINITIONS_NOTE,
    }


def fmt_frame(frame):
    """Human format for the frame — FIRST section of report output,
    so every number below is read inside the frame."""
    lines = []
    cap = frame.get("capture")
    if cap is None:
        lines.append(f"Frame:              {FRAME_VERSION_NOTE}")
    else:
        def _s(v):
            return str(v) if v is not None else "n/a"
        lines.append(
            f"Frame:              tool {_s(cap.get('tool_version'))} | "
            f"kernel {_s(cap.get('kernel'))} | "
            f"trace-cmd {_s(cap.get('trace_cmd'))}"
        )
        lines.append(
            f"                    device {_s(cap.get('accel_device'))} | "
            f"pci {_s(cap.get('pci_id'))} | fw {_s(cap.get('fw_version'))}"
        )
        tps = cap.get("tracepoints_enabled")
        tp = ", ".join(tps) if tps else "n/a"
        lines.append(f"                    tracepoints: {tp}")
    clk = frame.get("npu_clk_mhz")
    if clk is not None:
        lines.append(
            f"                    NPU clk over window: "
            f"p10/p50/p90 {clk['p10']}/{clk['p50']}/{clk['p90']} MHz "
            f"({clk['n']} sidecar samples)"
        )
    else:
        lines.append(f"                    NPU clk: {frame['npu_clk_note']}")
    lines.append(f"                    definitions: {frame['definitions']}")
    return lines


def _fmt(summary):
    lines = []
    # frame is a HARD section of report output (DESIGN.md §FRAME); direct
    # summarize() callers get the disclosed absence, not a KeyError
    frame = summary.get("frame") or {
        "capture": None,
        "npu_clk_mhz": None,
        "npu_clk_note": "n/a (frame not computed by this call)",
        "definitions": DEFINITIONS_NOTE,
    }
    lines.extend(fmt_frame(frame))
    lines.append(
        f"NPU busy:           {summary['busy_pct']:.1f}%"
        f"  ({BUSY_WINDOW_NOTE}"
        f"{'; aggregate, lanes below' if summary['busy_pct'] > 100 else ''})"
    )
    for lane in summary.get("busy_pct_by_lane", []):
        lines.append(
            f"  lane {lane['hwctx']}: {lane['busy_pct']:.1f}%"
            f"  ({lane['jobs']} jobs)"
        )
    lines.append(
        f"Jobs:               {summary['jobs']}"
        f"  (dispatch {summary['dispatch_per_s']:.1f}/s)"
    )
    lat = summary["latency_ms"]
    def _num(v, spec=".2f"):
        # degenerate captures (zero complete job pairs) leave these
        # None; n/a is honest, a TypeError is not
        return f"{v:{spec}}" if v is not None else "n/a"

    lines.append(
        f"Latency p50/p95/max {_num(lat['p50'])} / {_num(lat['p95'])} / "
        f"{_num(lat['max'])} ms"
    )
    if "split" in summary:
        sp = summary["split"]
        sub = sp["submit_ms"]
        dev = sp["device_ms"]
        lines.append(
            f"Split (complete jobs): submit p50/max "
            f"{_num(sub['p50'], '.3f')}/{_num(sub['max'], '.3f')} ms"
        )
        lines.append(
            f"                       device p50/p95/max "
            f"{_num(dev['p50'], '.2f')}/{_num(dev['p95'], '.2f')}/"
            f"{_num(dev['max'], '.2f')} ms"
        )
        lines.append(
            f"No-fence jobs:         {sp['n_no_fence']}  "
            "(failed submit or trace truncation — indistinguishable)"
        )
        if sp["n_anomaly"] > 0:
            lines.append(
                f"Anomaly jobs:          {sp['n_anomaly']}  "
                f"({sp['anomaly_note']})"
            )
        if sp["n_no_run"] or sp["n_run_only"]:
            lines.append(
                f"Partial jobs:          {sp['n_no_run']} head-truncated "
                "(sent+fence, no run), "
                f"{sp['n_run_only']} run-only (dropped sent) — counted, "
                "never attributed time"
            )
        lines.append(
            f"Split definitions:     {sp['definitions']}"
        )
    elif summary.get("split_note"):
        lines.append(f"note: {summary['split_note']}")
    if "bound" in summary:
        lines.extend(fmt_bound(summary["bound"]))
    else:
        lines.append(
            "Bound: no model metadata supplied — bound classification "
            "unavailable (--model-meta FILE)"
        )
    irqpj = _num(summary["irq_per_job"])
    lines.append(
        f"Mailbox IRQ:        {summary['mailbox_irq']}"
        f"            ({irqpj} per job)"
    )
    lines.append(f"Trace window:       {summary['window_s']:.3f} s")
    parts = []
    for proc in summary["per_process"]:
        hw = ", ".join(
            f"{name} ({count})"
            for name, count in sorted(
                proc["hwctx"].items(), key=lambda kv: -kv[1]
            )
        )
        parts.append(f"{proc['comm']}-{proc['pid']}: {proc['jobs']} jobs, {hw}")
    lines.append("Per-process:        " + ("; ".join(parts) if parts else "n/a"))
    if summary.get("energy_per_job_mj_median") is not None:
        lines.append(
            f"Energy/job (derived): {summary['energy_per_job_mj_median']:.3f} mJ "
            f"median ({summary['energy_jobs_integrated']} jobs integrated; "
            f"per-job sum {summary['energy_per_job_sum_mj']:.1f} mJ — "
            "overlapping lanes share power, not a device total)"
        )
    if summary.get("phase_decomposition_note"):
        lines.append(f"note: {summary['phase_decomposition_note']}")
    if "phase_decomposition" in summary:
        lines.extend(fmt_phases(summary["phase_decomposition"]))
    return "\n".join(lines)


def find_trace(path_arg):
    """Explicit path, or the newest ./xdna-trace-*.json in cwd."""
    if path_arg:
        return path_arg
    # exclude correlate output: it is newer than the raw trace and
    # would shadow it (and its sidecar name would not match)
    candidates = [c for c in glob.glob("xdna-trace-*.json")
                  if not c.endswith(".correlated.json")]
    if not candidates:
        return None
    # F-06: newest-mtime + name tie-break, the shared rule (paths.newest)
    # that recover also uses — one definition of "newest" everywhere.
    return paths.newest(candidates)


def fmt_bound(bound):
    """Human format for the CAND-2 Bound section (amendment v1.1)."""
    meta_name = bound.get("meta_file") or "metadata"
    lines = [
        f"Bound ({bound['model']}, meta supplied: {meta_name}):"
    ]
    c = bound["clusters"]
    lines.append(
        f"  clusters: {c['n']} (matched {c['matched']}; "
        f"unmatched {c['unmatched']})"
    )
    fl = bound.get("floors", {})
    if fl:
        lines.append(
            "  floors/token: DRAM "
            f"{fl['per_token_dram_ms']:.2f} ms, compute "
            f"{fl['per_token_compute_ms']:.2f} ms, binding "
            f"{fl['per_token_binding_ms']:.2f} ms (count-weighted)"
        )
    agg = bound.get("aggregate", {})
    src = bound.get("t_token_source") or agg.get("t_token_source") or "n/a"
    if agg.get("t_token_ms") is not None:
        lines.append(
            (f"  R_agg: T_token {agg['t_token_ms']:.2f} ms / "
             f"sum_floors {agg['floor_ms']:.2f} ms = "
             f"{agg['r_agg']:.2f}" if agg.get("r_agg") is not None else
             f"  R_agg: T_token {agg['t_token_ms']:.2f} ms / "
             f"sum_floors n/a")
            + f"  (source: {src})"
        )
    else:
        lines.append(
            f"  R_agg: T_token n/a (source: {src}) — no token count "
            "(pass --correlated with SSE)"
        )
    tnote = bound.get("t_token_note") or agg.get("t_token_note")
    if tnote:
        lines.append(f"  T_token note: {tnote}")
    sg = bound.get("structural_gate", {})
    if sg.get("bundled"):
        lines.append(f"  {sg['message']}")
    for band in bound["bands"]:
        if band["matched_layer"] is None:
            if sg.get("bundled"):
                lines.append(
                    f"  band {band['median_ms']:6.1f} ms  de-queued "
                    f"(n={band['n']}; no layer identity)"
                )
            else:
                lines.append(
                    f"  band {band['median_ms']:6.1f} ms  unmatched"
                )
        else:
            lines.append(
                f"  band {band['median_ms']:6.1f} ms  \u2248 "
                f"{band['matched_layer']}   R_mem {band['r_mem']:.2f}  "
                f"R_comp {band['r_comp']:.2f}  \u2192 "
                f"{band['classification']}"
            )
    lay = bound["layers"]
    if lay["unmatched"] or lay["unmodeled_other"]:
        extra = []
        if lay["unmatched"]:
            extra.append("unmatched: "
                         + bounds_mod.format_name_list(lay["unmatched"]))
        if lay["unmodeled_other"]:
            extra.append("unmodeled (class other): "
                         + bounds_mod.format_name_list(
                             lay["unmodeled_other"]))
        lines.append(f"  layers: {lay['n']} ({'; '.join(extra)})")
    bv = bound.get("band_verdict")
    if bv is not None:
        if bv["arm"] == "mixed":
            parts = [
                f"{arm} {p['pct']:.0f}% ({p['clusters']} clusters)"
                for arm, p in sorted(bv["partition"].items())
            ]
            uncl = bv.get("unclassified", {})
            lines.append(
                f"  bands verdict: mixed — " + ", ".join(parts)
                + f"; unclassified {uncl.get('pct', 0.0):.0f}% "
                  f"({uncl.get('clusters', 0)} clusters)"
            )
        elif bv["arm"] not in ("unclassified",):
            lines.append(
                f"  bands verdict: {bv['arm']} ({bv['label']}) — "
                f"{bv['matched_time_pct']:.0f}% of classified time"
            )
    v = bound["verdict"]
    if v["arm"] == "withheld":
        lines.append(f"  verdict: withheld — {v['reason']}")
    elif v["arm"] == "mixed":
        parts = [
            f"{arm} {p['pct']:.0f}% ({p['clusters']} clusters)"
            for arm, p in sorted(v.get("partition", {}).items())
        ]
        uncl = v.get("unclassified", {})
        lines.append(
            f"  verdict: mixed — " + ", ".join(parts)
            + f"; unclassified {uncl.get('pct', 0.0):.0f}%"
        )
    else:
        extra = ""
        if v.get("r_agg") is not None:
            extra = f" — R_agg {v['r_agg']:.2f}"
        elif v.get("matched_time_pct") is not None:
            extra = (f" — {v['matched_time_pct']:.0f}% of matched token "
                     f"time, R\u0304 {v['r_weighted_mean']:.2f}")
        lines.append(f"  verdict: {v['arm']} ({v['label']}){extra}")
        if v.get("residual_path"):
            lines.append("  residual path (H3):")
            for item in v["residual_path"]:
                lines.append(f"    - {item}")
    ser = bound.get("serialization")
    if ser:
        lines.append(
            f"  serialization: {ser['cycle_length_jobs']}-job cycle "
            f"detected, stagger {ser['stagger_us']:.1f} \u00b5s between "
            f"consecutive submissions (max {ser['stagger_max_us']:.1f} "
            f"\u00b5s, n={ser['jobs']})"
        )
    ts = bound["tok_s"]
    pred = ("n/a" if ts["predicted"] is None
            else f"{ts['predicted']:.1f}")
    obs_val = ts.get("observed")
    if obs_val is None:
        obs_val = ts.get("effective_observed")
    obs = ("n/a" if obs_val is None else f"{obs_val:.1f}")
    if ts["ratio"] is not None:
        gate = ("within gate" if ts["within_gate"]
                else ts["note"])
        lines.append(
            f"  tok/s: predicted {pred} vs observed {obs} "
            f"(ratio {ts['ratio']:.2f}; {gate})"
        )
    else:
        lines.append(
            f"  tok/s: predicted {pred} vs observed {obs} ({ts['note']})"
        )
    assumptions = bound["assumptions"]
    if assumptions:
        lines.append(f"  assumptions: {assumptions[0]}")
        for a in assumptions[1:]:
            lines.append(f"               {a}")
    return lines


def fmt_phases(pd):
    """Human format for the E4 phase_decomposition section (spec §Output
    contract): one line per cycle position plus a firmware line and the
    dominance flag."""
    lines = [
        "Phase decomposition: mode {}, k={}, jobs/token {:.2f}, "
        "{} tokens, {} decode jobs, purity {:.2f}".format(
            pd["mode"], pd["k"], pd["jobs_per_token"], pd["tokens"],
            pd["decode_jobs"], pd["cycle_purity"])
    ]
    for p in pd["positions"]:
        med = ("n/a" if p["dur_ms_median"] is None
               else f"{p['dur_ms_median']:.3f}")
        lines.append(
            f"  pos {p['pos']}: {p['jobs']} jobs, median {med} ms, "
            f"{p['share_pct']:.1f}% of cycle")
    fw = pd["firmware"]
    bmed = ("n/a" if fw["bracket_ms_median"] is None
            else f"{fw['bracket_ms_median']:.3f}")
    bshare = ("n/a" if fw["bracket_share_pct"] is None
              else f"{fw['bracket_share_pct']:.1f}")
    lines.append(
        f"  firmware bracket: median {bmed} ms, {bshare}% of cycle, "
        f"pairing {fw['pairing']}, ambiguous {fw['ambiguous']}")
    if pd.get("prefill_rule"):
        lines.append(f"  prefill rule: {pd['prefill_rule']}")
    if pd.get("incomplete_pairs"):
        lines.append(f"  incomplete pairs: {pd['incomplete_pairs']} (counted, never invented)")
    lines.append(f"  dominance: {pd['dominance']}")
    return lines


def fmt_request_sections(correlation):
    """Per-request sections from a correlate merged JSON."""
    lines = ["Requests (correlated):"]
    for r in correlation.get("requests", []):
        tok = (
            f"  {r['tok_per_s']:.1f} tok/s  ({r['completion_tokens']} tokens)"
            if "tok_per_s" in r
            else ""
        )
        p50 = f"  p50 {r['p50_ms']:.1f} ms" if r.get("p50_ms") is not None else ""
        lines.append(
            f"  {r['request_id']}  {r['duration_s']:.2f} s"
            f"  {r['jobs']} jobs  {r['lane_max_pct']:.1f}% lane-max{tok}{p50}"
        )
    return "\n".join(lines) if len(lines) > 1 else "Requests (correlated): none"


def main(args):
    path = find_trace(args.trace)
    if path is None or not os.path.isfile(path):
        print("error: no trace JSON found (pass one or run in a directory "
              "with xdna-trace-*.json)", file=sys.stderr)
        return 1
    try:
        trace = jsonio.load_json_path(
            path, MAX_JSON_BYTES, desc="trace JSON"
        )
        # v0.6.0: power sidecar is enrichment — absent => warn, never fail
        # (the frame's clock line DISCLOSES the absence — hard feature,
        # DESIGN.md §FRAME — but report still exits 0)
        samples = None
        clks = None
        sc = power_mod.find_sidecar(path)
        sidecar_present = sc is not None
        if sc:
            try:
                _, samples, clks = power_mod.load_sidecar(sc)
            except (
                ValueError, TypeError, KeyError, UnicodeDecodeError,
                RecursionError, OSError, OverflowError,
            ) as exc:
                print(f"warning: ignoring power sidecar {sc}: {exc}",
                      file=sys.stderr)
        else:
            print("note: no power sidecar next to this trace — "
                  "energy figures omitted (record with xdna-trace >= 0.6 "
                  "to get them)", file=sys.stderr)
        # --phases (E4): completion_tokens and the decode span come from
        # the correlate output (E3 prerequisite) — read it up front so
        # summarize can compute the decomposition; the request section
        # below is unchanged
        correlation = None
        _need_corr = getattr(args, "phases", False) or getattr(
            args, "model_meta", None)
        if _need_corr and getattr(args, "correlated", None):
            try:
                correlation = jsonio.load_json_path(
                    args.correlated, MAX_JSON_BYTES,
                    desc="correlated JSON",
                ).get("correlation")
            except (
                OSError, ValueError, RecursionError, AttributeError,
                TypeError, OverflowError,
            ) as exc:
                print(f"error: cannot read {args.correlated}: {exc}",
                      file=sys.stderr)
                return 1
            if correlation is None:
                print(
                    f"error: {args.correlated} has no correlation section "
                    "(not a correlate output)",
                    file=sys.stderr,
                )
                return 1
        completion_tokens = None
        decode_span_us = None
        request_spans_us = None
        if correlation is not None:
            reqs = correlation.get("requests", [])
            total_tokens = sum(
                r.get("completion_tokens", 0) or 0 for r in reqs)
            completion_tokens = total_tokens or None
            spans = [
                (r["start_ns"] / 1000.0, r["end_ns"] / 1000.0)
                for r in reqs if "start_ns" in r and "end_ns" in r
            ]
            if spans:
                # per-request spans drive the E4 decode window (prefill
                # excluded inside each request); the aggregate min/max
                # span only bounds the firmware bracket search
                request_spans_us = spans
                decode_span_us = (min(s[0] for s in spans),
                                  max(s[1] for s in spans))
        summary = summarize(
            trace, samples, phases=getattr(args, "phases", False),
            completion_tokens=completion_tokens,
            decode_span_us=decode_span_us,
            request_spans_us=request_spans_us)
        summary["frame"] = build_frame(trace, clks, sidecar_present)
        model_meta_path = getattr(args, "model_meta", None)
        if model_meta_path:
            try:
                with open(model_meta_path, "r", encoding="utf-8") as fh:
                    meta_text = fh.read(1_000_001)
                if len(meta_text) > 1_000_000:
                    print(
                        f"error: {model_meta_path}: model metadata too "
                        "large (>1 MB)", file=sys.stderr)
                    return 1
            except (OSError, UnicodeDecodeError) as exc:
                print(
                    f"error: cannot read model metadata {model_meta_path}: "
                    f"{exc}", file=sys.stderr)
                return 1
            observed_tok_s = None
            if correlation is not None:
                observed_tok_s = bounds_mod.observed_tok_s_from_requests(
                    correlation.get("requests", []))
            clock_p50 = None
            if clks:
                cstats = power_mod.clock_stats(clks)
                if cstats is not None:
                    clock_p50 = cstats.get("p50")
            overhead_us = getattr(args, "fixed_overhead_us", None)
            if overhead_us is not None and overhead_us < 0:
                print(
                    f"error: {model_meta_path}: bounds gate failed "
                    f"[fixed-overhead]: --fixed-overhead-us must be "
                    f"non-negative, got {overhead_us:g}",
                    file=sys.stderr)
                return 1
            ctx = bound_capture_context(
                trace, correlation, clks, sidecar_present,
                phases=getattr(args, "phases", False))
            telemetry_decode_ms, telemetry_note = request_decode_telemetry(
                correlation)
            try:
                bound = bounds_mod.analyze_bound(
                    meta_text,
                    [r["dequeued_ms"] for r in ctx["records"]],
                    blob_bytes=getattr(args, "model_blob_bytes", None),
                    observed_tok_s=observed_tok_s,
                    fixed_overhead_ms=(
                        (overhead_us or 0.0) / 1000.0),
                    clock_p50_mhz=clock_p50,
                    meta_file=os.path.basename(model_meta_path),
                    completion_tokens=completion_tokens,
                    device_time_ms=ctx["device_time_ms"],
                    decode_jobs=ctx["decode_jobs"],
                    capture=ctx["capture"],
                    serialization=ctx["serialization"],
                    telemetry_decode_ms=telemetry_decode_ms,
                    telemetry_note=telemetry_note,
                )
            except bounds_mod.BoundsError as exc:
                print(f"error: {model_meta_path}: {exc}", file=sys.stderr)
                return 1
            summary["bound"] = bound
        elif getattr(args, "model_blob_bytes", None) is not None:
            print(
                "error: --model-blob-bytes requires --model-meta FILE",
                file=sys.stderr)
            return 1
    except (
        ValueError, TypeError, KeyError, UnicodeDecodeError,
        RecursionError, OSError, OverflowError,
    ) as exc:
        print(f"error: {path}: {exc}", file=sys.stderr)
        return 1
    try:
        if args.json:
            out_text = jsonio.dumps_strict(summary, indent=2)
        else:
            out_text = _fmt(summary)
    except (
        ValueError, TypeError, KeyError, OverflowError, RecursionError
    ) as exc:
        print(f"error: {path}: cannot format summary: {exc}",
              file=sys.stderr)
        return 1
    print(out_text)
    if getattr(args, "correlated", None):
        if correlation is None:
            try:
                correlation = jsonio.load_json_path(
                    args.correlated, MAX_JSON_BYTES,
                    desc="correlated JSON",
                ).get("correlation")
            except (
                OSError, ValueError, RecursionError, AttributeError,
                TypeError, OverflowError,
            ) as exc:
                print(f"error: cannot read {args.correlated}: {exc}",
                      file=sys.stderr)
                return 1
            if correlation is None:
                print(
                    f"error: {args.correlated} has no correlation section "
                    "(not a correlate output)",
                    file=sys.stderr,
                )
                return 1
        print(fmt_request_sections(correlation))
    return 0
