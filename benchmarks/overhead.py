"""xdna-trace overhead benchmark — paired decode-rate measurement.

Protocol (MA1-TASKS Task 4, SPEC M-A1 [OPEN-B]):
N paired runs, alternating tracing OFF / tracing ON, of a fixed
prompt (default 900 max_tokens, stream=true) against a Lemonade
server on 127.0.0.1:13305 (/v1/chat/completions).

Each run measures decode tok/s from streamed chunk timestamps:
    tokens  = total tokens received (1 per content chunk; the final
              chunk's usage.completion_tokens wins if present)
    span    = last chunk ts - first chunk ts (decode window only —
              prompt processing time is excluded)
    tok/s   = tokens / span

The ON runs wrap the same streaming workload in the verified
capture pattern from Task 2 by shelling out to
`sudo xdna-trace record -o PREFIX -- python overhead.py --_worker`,
so tracepoint state save/restore and the start/stop/extract
sequence are the record subcommand's, not duplicated here.

Pass criterion: mean overhead (off - on) / off <= --threshold
(default 5%).

THIS SCRIPT REQUIRES THE LIVE HOST (root, /sys/kernel/tracing,
network). The orchestrator executes it and pastes the output into
benchmarks/RESULTS.md. The tok/s math itself (toks_per_second,
summarize_runs, SSE parsing) is unit-tested offline against
recorded chunk fixtures in tests/fixtures/.
"""
import argparse
import json
import statistics
import subprocess
import sys
import time
import urllib.request

DEFAULT_URL = "http://127.0.0.1:13305/v1/chat/completions"
DEFAULT_MODEL = "gemma3-1b-FLM"
DEFAULT_PROMPT = (
    "Write a long, detailed technical explanation of how the Linux "
    "kernel ftrace subsystem records tracepoint events, covering "
    "ring buffers, timestamps, and how trace-cmd extracts them. "
    "Keep going until you run out of room."
)
DEFAULT_MAX_TOKENS = 900
DEFAULT_THRESHOLD = 5.0
DEFAULT_RUNS = 10
SYS_SCRIPT = __file__


def parse_sse_data_line(line):
    """Parse one SSE `data: {...}` line into a (tokens, usage) tuple.

    Returns (None, None) for non-data lines, [DONE] sentinels and
    keepalive/empty chunks. `tokens` counts 1 per chunk carrying
    delta content; `usage` is the final chunk's usage dict when
    present (Lemonade/OpenAI-compatible servers may include it).
    """
    if not line.startswith("data:"):
        return None, None
    payload = line[len("data:"):].strip()
    if not payload or payload == "[DONE]":
        return None, None
    try:
        obj = json.loads(payload)
    except json.JSONDecodeError:
        return None, None
    choices = obj.get("choices") or []
    has_content = False
    if choices:
        delta = choices[0].get("delta") or {}
        if delta.get("content"):
            has_content = True
    return (1 if has_content else 0), obj.get("usage")


def stream_completion(url, model, prompt, max_tokens, clock=time.monotonic):
    """One streamed completion -> list of {ts, tokens} chunks.

    `ts` values come from `clock` at the moment each SSE data line
    is consumed, so offline tests can inject a deterministic clock.
    """
    body = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "stream": True,
        }
    ).encode()
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
    )
    chunks = []
    usage = None
    with urllib.request.urlopen(req, timeout=300) as resp:
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            tokens, line_usage = parse_sse_data_line(line)
            if tokens is None:
                continue
            if line_usage:
                usage = line_usage
            chunks.append({"ts": clock(), "tokens": tokens})
    if usage and usage.get("completion_tokens") is not None:
        # trust the server's own count over the per-chunk estimate
        total = int(usage["completion_tokens"])
        received = sum(c["tokens"] for c in chunks)
        if chunks and total > received:
            chunks[-1]["tokens"] += total - received
    return chunks


def toks_per_second(chunks):
    """Decode tok/s from a list of {ts, tokens} chunks.

    Span is first-chunk-ts .. last-chunk-ts (decode window only).
    Returns None for zero/one chunk or a zero span.
    """
    if len(chunks) < 2:
        return None
    span = chunks[-1]["ts"] - chunks[0]["ts"]
    if span <= 0:
        return None
    return sum(c["tokens"] for c in chunks) / span


def summarize_runs(off_rates, on_rates, threshold=DEFAULT_THRESHOLD):
    """Compare paired run rates -> summary dict with verdict.

    overhead_pct = (mean_off - mean_on) / mean_off * 100
    (positive = tracing cost decode rate). Passes when
    overhead_pct <= threshold. stdev is the sample stdev.
    """
    if not off_rates or not on_rates:
        raise ValueError("need at least one run per mode")
    mean_off = statistics.mean(off_rates)
    mean_on = statistics.mean(on_rates)
    stdev_off = statistics.stdev(off_rates) if len(off_rates) > 1 else 0.0
    stdev_on = statistics.stdev(on_rates) if len(on_rates) > 1 else 0.0
    overhead_pct = 100.0 * (mean_off - mean_on) / mean_off
    return {
        "n_off": len(off_rates),
        "n_on": len(on_rates),
        "off_mean": mean_off,
        "off_stdev": stdev_off,
        "on_mean": mean_on,
        "on_stdev": stdev_on,
        "overhead_pct": overhead_pct,
        "threshold_pct": threshold,
        "verdict": "PASS" if overhead_pct <= threshold else "FAIL",
    }


def render_markdown(summary, runs, meta):
    """Markdown block for benchmarks/RESULTS.md."""
    lines = [
        "## Overhead benchmark results",
        "",
        f"- date: {meta['date']}",
        f"- kernel: {meta['kernel']}",
        f"- model: {meta['model']} ({meta['url']})",
        f"- N: {summary['n_off']} off + {summary['n_on']} on, "
        f"{meta['max_tokens']} max_tokens, stream",
        "",
        "| run | mode | tok/s |",
        "|-----|------|-------|",
    ]
    for i, (mode, rate) in enumerate(runs, 1):
        lines.append(f"| {i} | {mode} | {rate:.2f} |")
    lines += [
        "",
        f"- off: {summary['off_mean']:.2f} ± "
        f"{summary['off_stdev']:.2f} tok/s",
        f"- on:  {summary['on_mean']:.2f} ± "
        f"{summary['on_stdev']:.2f} tok/s",
        f"- delta: {summary['overhead_pct']:+.2f}% "
        f"(threshold {summary['threshold_pct']:.1f}%)",
        f"- verdict: **{summary['verdict']}**",
        "",
    ]
    return "\n".join(lines)


def _run_worker(out_file, url, model, max_tokens):
    """Internal: one streaming run, result JSON written to out_file."""
    chunks = stream_completion(url, model, DEFAULT_PROMPT, max_tokens)
    rate = toks_per_second(chunks)
    with open(out_file, "w") as fh:
        json.dump({"tok_s": rate, "chunks": len(chunks)}, fh)
    return 0 if rate else 1


def run_paired(args):
    """Drive N alternating off/on runs; return (summary, runs, meta)."""
    off_rates, on_rates, runs = [], [], []
    prefix = f"xdna-trace-bench-{time.strftime('%Y%m%d-%H%M%S')}"
    for i in range(args.runs):
        mode = "off" if i % 2 == 0 else "on"
        out = f"{prefix}-run{i}-{mode}.json"
        worker_cmd = [
            sys.executable,
            SYS_SCRIPT,
            "--_worker",
            "--out-file",
            out,
            "--url",
            args.url,
            "--model",
            args.model,
            "--max-tokens",
            str(args.max_tokens),
        ]
        if mode == "on":
            # invoke via this interpreter's module path: `xdna-trace` is
            # not necessarily on sudo's PATH (PEP 668 venv install)
            cmd = (
                ["sudo", sys.executable, "-m", "xdna_trace.cli", "record",
                 "-o", f"{prefix}-run{i}"]
                + ["--"]
                + worker_cmd
            )
        else:
            cmd = worker_cmd
        print(f"run {i + 1}/{2 * args.runs} ({mode}) ...", file=sys.stderr)
        subprocess.run(cmd, check=True)
        with open(out) as fh:
            result = json.load(fh)
        if not result["tok_s"]:
            raise RuntimeError(f"run {i} ({mode}) produced no tokens")
        rate = result["tok_s"]
        runs.append((mode, rate))
        (off_rates if mode == "off" else on_rates).append(rate)
    summary = summarize_runs(off_rates, on_rates, args.threshold)
    meta = {
        "date": time.strftime("%Y-%m-%d"),
        "kernel": subprocess.run(
            ["uname", "-r"], capture_output=True, text=True, check=True
        ).stdout.strip(),
        "model": args.model,
        "url": args.url,
        "max_tokens": args.max_tokens,
    }
    return summary, runs, meta


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--runs", type=int, default=DEFAULT_RUNS)
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS)
    ap.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    ap.add_argument("--_worker", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--out-file", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args._worker:
        return _run_worker(args.out_file, args.url, args.model, args.max_tokens)
    summary, runs, meta = run_paired(args)
    print(render_markdown(summary, runs, meta))
    return 0 if summary["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
