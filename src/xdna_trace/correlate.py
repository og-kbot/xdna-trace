"""xdna-trace correlate — join request spans onto a trace (M-A2 Task 3).

    xdna-trace correlate TRACE.json --journal F [--sse F ...] [-o OUT]

Post-processing only: the trace must carry clock metadata
AND the recording host's journal-TZ offset (xdna-trace >= 0.4.1);
without either the join is refused — never guessed.

Output:
- a merged Perfetto JSON (default TRACE-stem + .correlated.json):
  request spans as duration bars on a per-request `requests` lane
  (pid = the journal's lemond pid), job bars and debug_point events
  unchanged, plus a "correlation" section consumed by
  `report --correlated`.
- a per-request summary table on stdout:

    req-1  2.55 s  36 jobs  58.3% lane-max  28.6 tok/s  p50 16.1 ms

  tok/s appears only when SSE sidecars are supplied; jobs/lane-max/p50
  come from job bars strictly contained in the request span
  (start_ns <= ts <= end_ns).
"""
import os
import sys
import time
from datetime import datetime

from . import jsonio
from . import power as power_mod
from .adapters import lemonade_journal, sse_workload
from .report import _nearest_rank, _union_duration_us
from .spans import MissingClockMetadata, clock_from_trace, join_spans

REQUESTS_CAT = "requests"

# Input size caps (documented in SECURITY.md); aliases are inspectable
# and monkeypatchable by callers/tests.
MAX_JSON_BYTES = jsonio.MAX_JSON_BYTES
MAX_JOURNAL_BYTES = jsonio.MAX_JOURNAL_BYTES
MAX_JOURNAL_LINE_CHARS = jsonio.MAX_JOURNAL_LINE_CHARS


def _events_ns(trace):
    """traceEvents with ts converted microseconds -> monotonic ns."""
    return [
        {**e, "ts": int(e["ts"] * 1000)}
        for e in trace["traceEvents"]
        if isinstance(e, dict) and isinstance(e.get("ts"), (int, float))
    ]


def _job_bars(events):
    return [
        e
        for e in events
        if e.get("ph") == "X" and e.get("name") == "NPU job"
    ]


def per_request_stats(span, events, samples=None):
    """Containment stats for one request over its joined events."""
    bars = _job_bars(events)
    durs_ms = sorted(b["dur"] / 1000.0 for b in bars)
    p50 = _nearest_rank(durs_ms, 50)
    span_us = span.duration_ns / 1000.0
    lanes = {}
    for b in bars:
        s = max(b["ts"], span.start_ns) / 1000.0
        e = min(b["ts"] + b["dur"] * 1000, span.end_ns) / 1000.0
        if e > s:
            lanes.setdefault(b.get("args", {}).get("hwctx"), []).append((s, e))
    lane_max = (
        max(_union_duration_us(ivs) / span_us for ivs in lanes.values())
        if lanes and span_us
        else 0.0
    )
    stats = {
        "request_id": span.request_id,
        "pid": span.pid,
        "label": span.label,
        "start_ns": span.start_ns,
        "end_ns": span.end_ns,
        "duration_s": span.duration_ns / 1e9,
        "jobs": len(bars),
        "lane_max_pct": 100.0 * lane_max,
        "p50_ms": p50,
    }
    # v0.6.0: derived request energy (D3) — omitted when the sidecar is
    # absent or the window has <2 samples (never invented)
    if samples:
        e = power_mod.energy_mj(samples, span.start_ns / 1000.0,
                                span.end_ns / 1000.0)
        if e is not None:
            stats["energy_mj"] = e
    return stats


def build_merged(trace, joined, sse_records, samples=None):
    """trace + request bars + correlation section -> merged trace dict."""
    merged = jsonio.loads_strict(jsonio.dumps_strict(trace))  # bars/debug points kept
    events = merged["traceEvents"]
    requests = []
    for i, entry in enumerate(joined):
        span = entry["span"]
        stats = per_request_stats(span, entry["events"], samples)
        rec = sse_records.get(span.request_id) if sse_records else None
        if rec is not None:
            stats["completion_tokens"] = rec["completion_tokens"]
            # FLM usage telemetry passthrough (CAND-2 amendment v1.2);
            # absent keys stay absent, never zero-filled
            for key in ("prompt_tokens", "decode_duration_s",
                        "prefill_duration_s"):
                if key in rec:
                    stats[key] = rec[key]
            tok = sse_workload.tok_per_s(rec, span)
            if tok is not None:
                stats["tok_per_s"] = tok
            # incoherent combination (fresh-eyes F3): tokens attributed
            # but zero NPU jobs in the span means the SSE/journal order
            # no longer matches the capture — warn, don't silently
            # misalign sidecars
            if stats["tok_per_s"] and stats["jobs"] == 0:
                print(
                    f"warning: {span.request_id} has tok/s but 0 NPU "
                    "jobs in its span — the journal/SSE order likely "
                    "does not match this capture (stale requests in "
                    "the journal window?)",
                    file=sys.stderr,
                )
            # derived energy-per-token; omitted when either input is missing
            if "energy_mj" in stats and stats["completion_tokens"]:
                stats["energy_per_token_mj"] = (
                    stats["energy_mj"] / stats["completion_tokens"])
        requests.append(stats)
        events.append(
            {
                "name": span.request_id,
                "cat": REQUESTS_CAT,
                "ph": "X",
                "ts": span.start_ns / 1000.0,
                "dur": float(span.duration_ns) / 1000.0,
                "pid": span.pid,
                "tid": 700000 + i,  # one track per request on the lane
                "args": {
                    "comm": "requests",
                    "label": span.label,
                    "jobs": stats["jobs"],
                    **(
                        {"tok_per_s": round(stats["tok_per_s"], 2)}
                        if stats.get("tok_per_s") is not None
                        else {}
                    ),
                },
            }
        )
    events.append(
        {
            "name": "process_name",
            "ph": "M",
            "pid": joined[0]["span"].pid if joined else 0,
            "tid": 0,
            "args": {"name": "lemond-requests"},
        }
    )
    merged["correlation"] = {"requests": requests}
    return merged


def fmt_summary(requests):
    lines = []
    for r in requests:
        tok = (f"  {r['tok_per_s']:.1f} tok/s"
               if r.get("tok_per_s") is not None else "")
        e_tok = (f"  {r['energy_per_token_mj']:.1f} mJ/tok"
                 if "energy_per_token_mj" in r else "")
        tok = tok + e_tok if tok else e_tok
        p50 = f"  p50 {r['p50_ms']:.1f} ms" if r["p50_ms"] is not None else ""
        lines.append(
            f"{r['request_id']}  {r['duration_s']:.2f} s"
            f"  {r['jobs']} jobs  {r['lane_max_pct']:.1f}% lane-max"
            f"{tok}{p50}"
        )
    return "\n".join(lines)


def main(args):
    try:
        trace = jsonio.load_json_path(
            args.trace, MAX_JSON_BYTES, desc="trace JSON"
        )
    except (OSError, ValueError, OverflowError, RecursionError) as exc:
        print(f"error: cannot read trace {args.trace}: {exc}", file=sys.stderr)
        return 1
    if not isinstance(trace, dict) or not isinstance(
        trace.get("traceEvents"), list
    ):
        print(
            f"error: {args.trace}: not an xdna-trace JSON trace "
            '(expected {"traceEvents": [...], "clock": {...}})',
            file=sys.stderr,
        )
        return 1
    try:
        clock = clock_from_trace(trace)
    except (MissingClockMetadata, ValueError) as exc:
        print(f"error: {args.trace}: {exc}", file=sys.stderr)
        return 1
    # F-01: journal timestamps are naive local time; a process-TZ
    # mismatch used to join nothing and exit 0 — plausible-looking,
    # silently wrong. Refuse, don't guess (the subcommand's existing
    # policy for missing clock metadata and interleaved requests).
    recorded_tz = clock.get("journal_tz_offset_s")
    if recorded_tz is None:
        print(
            f"error: {args.trace} carries no journal-TZ metadata "
            "(journal_tz_offset_s); it was recorded with xdna-trace "
            "< 0.4.1 — re-record the trace. Journal timestamps are "
            "naive local time and the join must not guess.",
            file=sys.stderr,
        )
        return 1
    # DST-safe comparison: re-derive the offset the RUNNING timezone
    # would have had AT THE RECORDED INSTANT, not at correlate time.
    # Same zone, different season (recorded EST, correlate run in July)
    # therefore passes; only a genuinely different zone refuses.
    try:
        current_tz = int(
            datetime.fromtimestamp(
                clock["realtime_ns"] / 1e9
            ).astimezone().utcoffset().total_seconds()
        )
    except (ValueError, OverflowError, OSError) as exc:
        print(
            f"error: {args.trace}: invalid clock realtime_ns for "
            f"timezone check: {exc}",
            file=sys.stderr,
        )
        return 1
    if recorded_tz != current_tz:
        recorded_zone = clock.get("journal_tz_name")
        zone_hint = (
            f" (recording host zone: {recorded_zone})"
            if recorded_zone
            else ""
        )
        print(
            f"error: trace was recorded under UTC offset "
            f"{recorded_tz:+d}s{zone_hint} but correlate is running "
            f"under an offset of {current_tz:+d}s at the recorded "
            "instant; journal timestamps are naive local time, so "
            "the join would silently mis-attribute. Re-run under the "
            "recording host's timezone, e.g. TZ=<zone> xdna-trace "
            "correlate ... (a journal spanning a DST transition is "
            "still ambiguous by one hour).",
            file=sys.stderr,
        )
        return 1
    try:
        journal_text = jsonio.read_text_bounded(
            args.journal, MAX_JOURNAL_BYTES,
            max_line_chars=MAX_JOURNAL_LINE_CHARS,
            desc="journal",
        )
        spans = lemonade_journal.journal_spans_monotonic(
            trace, journal_text
        )
    except (OSError, ValueError, OverflowError, RecursionError) as exc:
        print(f"error: cannot read journal {args.journal}: {exc}", file=sys.stderr)
        return 1
    if not spans:
        # F-05: a mis-sliced journalctl window (or a grep mismatch) must
        # not look like a successful empty correlation.
        print(
            "warning: journal produced 0 request spans — check the "
            "journalctl --since window and the grep filter",
            file=sys.stderr,
        )

    joined = join_spans(spans, _events_ns(trace))

    # v0.6.0: power sidecar is enrichment — absent => note, never fail
    samples = None
    sc = power_mod.find_sidecar(args.trace)
    if sc:
        try:
            _, samples, _clks = power_mod.load_sidecar(sc)
        except (
            ValueError, RecursionError, OSError, TypeError, OverflowError
        ) as exc:
            print(f"warning: ignoring power sidecar {sc}: {exc}",
                  file=sys.stderr)
    else:
        print("note: no power sidecar next to this trace — "
              "energy-per-token omitted (record with xdna-trace >= 0.6)",
              file=sys.stderr)

    sse_records = {}
    if args.sse:
        for i, path in enumerate(args.sse):
            try:
                rec = sse_workload.parse_sse_file(path)
            except (
                OSError, ValueError, TypeError, KeyError,
                UnicodeDecodeError, RecursionError, OverflowError,
            ) as exc:
                print(f"error: cannot read SSE sidecar {path}: {exc}", file=sys.stderr)
                return 1
            if i >= len(spans):
                print(
                    f"warning: more SSE sidecars than journal requests; "
                    f"ignoring {path}",
                    file=sys.stderr,
                )
                continue
            sse_records[spans[i].request_id] = rec

    try:
        merged = build_merged(trace, joined, sse_records, samples)
    except (
        ValueError, TypeError, KeyError, OverflowError, RecursionError
    ) as exc:
        print(
            f"error: cannot build correlated trace: {exc}",
            file=sys.stderr,
        )
        return 1

    out = args.output
    if out is None:
        stem = args.trace[: -len(".json")] if args.trace.endswith(".json") else args.trace
        out = stem + ".correlated.json"
    if os.path.abspath(out) == os.path.abspath(args.trace):
        print("error: -o would overwrite the input trace", file=sys.stderr)
        return 1
    existed = os.path.exists(out)
    try:
        with open(out, "w") as fh:
            jsonio.dump_strict(merged, fh, separators=(",", ":"))
    except (
        OSError, ValueError, TypeError, OverflowError, RecursionError
    ) as exc:
        if not existed:
            try:
                os.unlink(out)
            except OSError:
                pass
        print(f"error: cannot write {out}: {exc}", file=sys.stderr)
        return 1

    print(fmt_summary(merged["correlation"]["requests"]))
    print(f"merged: {out} (clock offset {clock['realtime_ns'] - clock['monotonic_ns']} ns)")
    return 0
