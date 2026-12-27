#!/usr/bin/env python3
"""bench_matrix.py — benchmark harness v2 (Sprint 3).

Protocol authority: benchmarks/PROTOCOL.md. This script is a CLIENT
of the library, not a second pipeline: it calls record.main() and
correlate.main() — the same entry points a user's shell hits — and
public helpers from power/paths. It must not import record's private
names; if it needs one, the package grows a public seam instead.

Semantics (per DESIGN-draft.md):
- one cell = (model, workload class); N runs per cell
- each run: 30 s idle baseline (cell start), record capture whose
  workload command sleeps warmup / runs the request / sleeps the
  decay tail (so the boundary windows are INSIDE the capture),
  correlate, five-number extraction
- a failed run is recorded as failed (cause + rc); the matrix
  continues. Ctrl-C stops cleanly AFTER the current cell; no partial
  rows. rc: 0 if at least one cell row was written, 1 if the matrix
  itself could not run.
- output: outdir/cells.json (raw) + outdir/RESULTS-draft.md (table
  for human review — nothing is appended to RESULTS.md without a
  human reading it).
"""
import argparse
import json
import os
import re
import signal
import statistics
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from xdna_trace import correlate, power, record  # noqa: E402
from xdna_trace.cli import build_parser  # noqa: E402

FLM_URL = "http://127.0.0.1:13305/v1/chat/completions"
RUNS_PER_CELL = 3

# workload classes: prompt size (approx tokens), max_tokens, and the
# boundary windows (PROTOCOL.md: >=30 s pre, >=60 s post)
PROMPT_SHORT = "Explain the difference between a mutex and a semaphore."
PROMPT_LONG = PROMPT_SHORT * 16  # ~400 tokens
CLASSES = {
    "short-decode": {"prompt": PROMPT_SHORT, "max_tokens": 128,
                     "warmup_s": 30, "post_s": 60},
    "long-decode": {"prompt": PROMPT_SHORT, "max_tokens": 512,
                    "warmup_s": 30, "post_s": 60},
    "prefill-heavy": {"prompt": PROMPT_LONG, "max_tokens": 64,
                      "warmup_s": 30, "post_s": 60},
}
MODELS = ["gemma3-1b-FLM", "qwen3-it-4b-FLM"]


def idle_baseline(seconds=30):
    """Median NPU power over a quiet window (public sampler API)."""
    s = power.PowerSampler()
    s.start()
    time.sleep(seconds)
    s.stop()
    mws = [x["power_mw"] for x in s.samples if "power_mw" in x]
    return statistics.median(mws) if len(mws) >= 2 else None


def workload_script(cls, payload_path, sse_path):
    """sh -c script: sleep warmup; STREAMING request (curl -N — the
    only journal pattern lemonade_journal parses, and the only one
    with start+end timestamps); sleep decay tail. The boundary windows
    live inside the capture because record's workload mode ends when
    the command ends."""
    c = CLASSES[cls]
    return (
        f"sleep {c['warmup_s']}; "
        f"curl -s -N -m 180 {FLM_URL} -H 'Content-Type: application/json' "
        f"-d @{payload_path} -o {sse_path}; "
        f"sleep {c['post_s']}"
    )


TELEMETRY_RE = re.compile(
    r"out=(\d+)\), ttft=([\d.]+)s, tps=([\d.]+)")


def parse_telemetry(journal_path):
    """Last 'Inference completed' line in the snapshot = this run
    (snapshot is taken immediately after the capture). Sources ttft,
    server tok/s, completion tokens — the protocol's server fields."""
    last = None
    with open(journal_path, errors="replace") as fh:
        for line in fh:
            m = TELEMETRY_RE.search(line)
            if m:
                last = m
    if last is None:
        return None
    return {"completion_tokens": int(last.group(1)),
            "ttft_ms": float(last.group(2)) * 1000,
            "tok_per_s": float(last.group(3))}


def snapshot_journal(outdir):
    """journalctl --user -u lemond -> text file (the fixture format)."""
    path = outdir / f"lemond-journal-{time.strftime('%H%M%S')}.txt"
    with open(path, "w") as fh:
        # -t lemond (syslog tag), NOT --user: the harness runs under
        # sudo, and root's user journal doesn't carry the user unit.
        # lemond's output lands in the system journal under its tag.
        subprocess.run(["journalctl", "-t", "lemond",
                        "--no-pager", "-o", "short"],
                       stdout=fh, check=True, timeout=60)
    return _trim_to_last_request(str(path))


def _trim_to_last_request(path):
    """Reduce the snapshot to the LAST balanced request block.

    The snapshot is taken immediately after the capture, so the last
    POST..completed block is this run's request. Live journals also
    carry broken sessions (client disconnects leave starts without
    completions) and correlate's parser correctly REFUSES them —
    so the harness hands it a clean, single-request journal instead.
    Trimming is data prep, not guessing: it selects, never edits."""
    with open(path, errors="replace") as fh:
        lines = fh.readlines()
    starts = [i for i, l in enumerate(lines)
              if l.rstrip().endswith(" - Streaming")]
    if not starts:
        return path
    i = starts[-1]
    j = next((k for k in range(i + 1, len(lines))
              if "Streaming completed" in lines[k]), None)
    if j is None:
        return path  # incomplete tail: leave it, correlate will refuse
    with open(path, "w") as fh:
        fh.writelines(lines[i:j + 5])  # telemetry follows completion
    return path


def extract_five(correlated_path, journal_path, prefix):
    """The five numbers for one run (PROTOCOL.md). Omitted stays
    omitted — this function never interpolates or invents. ttft/tok-s
    come from the journal Telemetry line, p50/energy from correlate,
    decode power from the sidecar."""
    req = None
    with open(correlated_path) as fh:
        merged = json.load(fh)
    for r in merged.get("correlation", {}).get("requests", []):
        if r.get("energy_mj") is not None:
            req = r
            break
    if req is None:
        return None
    usage = parse_telemetry(journal_path) or {}
    _, samples, _clks = power.load_sidecar(prefix + power.POWER_SUFFIX)
    in_win = [p for t, p in samples
              if req["start_ns"] / 1000 <= t <= req["end_ns"] / 1000]
    # derived here (not correlate): the token count comes from the
    # journal telemetry, not SSE records — same arithmetic, labeled
    # derived (D3)
    e_tok = (req["energy_mj"] / usage["completion_tokens"]
             if req.get("energy_mj") and usage.get("completion_tokens")
             else None)
    return {
        "ttft_ms": usage.get("ttft_ms"),
        "tok_per_s": usage.get("tok_per_s"),
        "p50_ms": req.get("p50_ms"),
        "energy_per_token_mj": e_tok,
        "decode_power_mw": (statistics.median(in_win) if len(in_win) >= 2
                            else None),
        "completion_tokens": usage.get("completion_tokens"),
        "request_s": req.get("duration_s"),
    }


def run_cell(model, cls, run_idx, outdir, journal):
    """One capture. Returns a row dict; failures are data, not errors."""
    tag = f"{model}-{cls}-r{run_idx}"
    prefix = str(outdir / f"bench-{tag}")
    payload = outdir / f"payload-{tag}.json"
    sse = outdir / f"sse-{tag}.jsonl"
    payload.write_text(json.dumps({
        "model": model, "stream": True,
        # include_usage drives Lemonade's "(Telemetry) Inference
        # completed" line — the ttft/tps/tokens source for the five
        # numbers; without it that line is not emitted
        "stream_options": {"include_usage": True},
        "messages": [{"role": "user",
                      "content": CLASSES[cls]["prompt"]}],
        "max_tokens": CLASSES[cls]["max_tokens"],
    }))
    argv = ["record", "-o", prefix, "--",
            "sh", "-c", workload_script(cls, payload, sse)]
    rc = record.main(_ns(argv))
    row = {"cell": f"{model}/{cls}", "run": run_idx, "record_rc": rc,
           "prefix": prefix}
    if rc != 0:
        row["status"] = f"record failed rc={rc}"
        return row
    merged = prefix + ".correlated.json"
    journal = snapshot_journal(outdir) if journal == "journald" else journal
    cor = ["correlate", prefix + ".json", "--journal", journal,
           "-o", merged]
    crc = correlate.main(_ns(cor))
    if crc != 0:
        row["status"] = f"correlate failed rc={crc}"
        return row
    try:
        nums = extract_five(merged, journal, prefix)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        row["status"] = f"extract failed: {exc}"
        return row
    if nums is None:
        row["status"] = "no request energy in correlated output"
        return row
    row.update(nums)
    row["status"] = "ok"
    return row


def _ns(argv):
    """argv list -> the args namespace the package mains expect."""
    return build_parser().parse_args(argv)


def summarize(rows):
    """Median + IQR per cell over ok rows (noise bars mandatory)."""
    by_cell = {}
    for r in rows:
        if r.get("status") == "ok":
            by_cell.setdefault(r["cell"], []).append(r)
    attempted = {}
    for r in rows:
        attempted[r["cell"]] = attempted.get(r["cell"], 0) + 1
    out = []
    for cell, rs in sorted(by_cell.items()):
        def med(key):
            vals = sorted(r[key] for r in rs if r.get(key) is not None)
            if not vals:
                return None
            # median of 1 run is valid; only the IQR needs 2+
            iqr = (vals[3 * len(vals) // 4] - vals[len(vals) // 4]
                   if len(vals) >= 2 else None)
            return {"median": statistics.median(vals), "iqr": iqr,
                    "n": len(vals)}
        out.append({"cell": cell,
                    "runs_ok": f"{len(rs)}/{attempted[cell]}",
                    "ttft_ms": med("ttft_ms"),
                    "tok_per_s": med("tok_per_s"),
                    "p50_ms": med("p50_ms"),
                    "energy_per_token_mj": med("energy_per_token_mj"),
                    "decode_power_mw": med("decode_power_mw")})
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--outdir", default=None)
    p.add_argument("--models", nargs="*", default=MODELS)
    p.add_argument("--classes", nargs="*", default=list(CLASSES))
    p.add_argument("--runs", type=int, default=RUNS_PER_CELL)
    p.add_argument("--baseline-s", type=int, default=30)
    p.add_argument("--journal", default="journald",
                   help="lemond journal file for correlate, or "
                        "'journald' to snapshot journalctl --user "
                        "-u lemond (default)")
    args = p.parse_args(argv)

    outdir = (Path(args.outdir) if args.outdir else
              Path(__file__).parent / "runs" /
              time.strftime("pass1-%Y%m%d-%H%M%S"))
    outdir.mkdir(parents=True, exist_ok=False)
    # walkthrough finding #4, harness edition: this script runs under
    # sudo, record's workload runs privilege-dropped — the workload's
    # curl must be able to write its SSE file here
    uid = int(os.environ.get("SUDO_UID", os.geteuid()))
    gid = int(os.environ.get("SUDO_GID", os.getegid()))
    os.chown(outdir, uid, gid)

    stop = {"flag": False}

    def onint(sig, frm):
        stop["flag"] = True
        print("\ninterrupt: finishing current cell, then stopping",
              file=sys.stderr)
    signal.signal(signal.SIGINT, onint)

    rows = []
    try:
        for model in args.models:
            for cls in args.classes:
                base = idle_baseline(args.baseline_s)
                print(f"cell {model}/{cls}: idle baseline {base} mW")
                for i in range(1, args.runs + 1):
                    row = run_cell(model, cls, i, outdir, args.journal)
                    row["idle_baseline_mw"] = base
                    rows.append(row)
                    print(f"  run {i}: {row['status']}")
                    if stop["flag"]:
                        break
                if stop["flag"]:
                    break
            if stop["flag"]:
                break
    except Exception as exc:  # harness failure, not cell failure
        print(f"harness error: {exc}", file=sys.stderr)
        if not rows:
            return 1

    (outdir / "cells.json").write_text(json.dumps(rows, indent=1))
    summary = summarize(rows)
    draft = ["## matrix pass (draft — human review before appending)",
             "", "| cell | runs ok | TTFT ms | tok/s | p50 ms | "
             "mJ/tok | decode mW |",
             "|---|---|---|---|---|---|---|"]
    for c in summary:
        def fmt(k):
            v = c[k]
            if not v:
                return "omitted"
            return (f"{v['median']:.2f} ±{v['iqr']:.2f}"
                    if v["iqr"] is not None
                    else f"{v['median']:.2f} (n=1, no IQR)")
        draft.append(f"| {c['cell']} | {c['runs_ok']} | "
                     f"{fmt('ttft_ms')} | {fmt('tok_per_s')} | "
                     f"{fmt('p50_ms')} | {fmt('energy_per_token_mj')} | "
                     f"{fmt('decode_power_mw')} |")
    (outdir / "RESULTS-draft.md").write_text("\n".join(draft) + "\n")
    print(f"wrote {outdir}/cells.json and RESULTS-draft.md "
          f"({len(rows)} rows)")
    return 0 if rows else 1


if __name__ == "__main__":
    sys.exit(main())
