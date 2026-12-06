# xdna-trace

[![CI](https://github.com/og-kbot/xdna-trace/actions/workflows/ci.yml/badge.svg)](https://github.com/og-kbot/xdna-trace/actions/workflows/ci.yml)

Capture and analyze amdxdna NPU kernel tracepoints: `trace-cmd
start/stop/extract` capture wrapper plus a `trace-cmd report` text
parser exporting Chrome Trace JSON (opens in ui.perfetto.dev).

What this is and isn't (vs. nvtop and friends): see
[docs/POSITIONING.md](docs/POSITIONING.md). Short version: profiler
and evidence generator, not a live monitor.

## Usage

    xdna-trace record [--duration S | -- CMD...] [-o PREFIX]
    xdna-trace report [TRACE.json] [--json] [--correlated MERGED.json]
    xdna-trace correlate TRACE.json --journal F [--sse F ...] [-o OUT]
    xdna-trace probe

- `record` requires root; it re-execs itself via `sudo` if needed.
  Capture uses the verified pattern: `trace-cmd start -e amdxdna` →
  workload → `trace-cmd stop` → `trace-cmd extract` (never
  `trace-cmd record` + SIGINT, which yields eventless dat files on
  trace-cmd 3.4.0). Tracepoint enable state is saved and restored
  (also on SIGINT/SIGTERM); if restore fails the saved state file
  `PREFIX.tracepoint-state.txt` is printed loudly.
- `report` prints NPU busy %, job count, latency percentiles,
  mailbox IRQ count, per-process attribution; `--json` emits the same
  fields as one JSON object. `--correlated MERGED.json` (a
  `correlate` output) appends per-request sections.
- `probe` checks tracepoint availability/drift (live host only).

## Request-span correlation (v0.3)

`correlate` joins Lemonade request spans onto a trace so a request's
tok/s lines up with its job bars — the M-A2 gate. Capture and
correlation stay decoupled: record normally, then post-process:

    sudo xdna-trace record --duration 10 -o run1          # embeds clock
    xdna-trace correlate run1.json --journal lemond.txt \
        --sse gen1.jsonl -o run1.correlated.json

How it works:

- `record` samples `time.time_ns()` + `CLOCK_MONOTONIC` *before*
  `trace-cmd start` and embeds both into the trace JSON as
  `"clock": {"realtime_ns": ..., "monotonic_ns": ...}` — the
  realtime↔monotonic offset that bridges journal wall clock to kernel
  trace timestamps. Traces without it are refused with an error,
  never guessed.
- The journal adapter parses lemond Info lines (`POST ... -
  Streaming` / `Streaming completed - 200 OK`, ms wall clock, no
  request IDs) into `RequestSpan`s with synthesized ids `req-1`,
  `req-2`, ... and the lemond PID from the log line.
- The join is strict containment (`start_ns <= event.ts <= end_ns`,
  monotonic ns). Jobs whose bars start inside the span are the
  request's; request spans with no events are reported, not dropped.
- The SSE sidecar (`.jsonl`, one `data: {...}` chunk per line) is the
tok/s source: `usage.completion_tokens` when the stream carries it,
otherwise the content-chunk count, over the span duration.

The merged JSON is a normal Perfetto trace plus a `requests` lane
(one track per request, pid = the lemond pid); job bars and
debug_point events are unchanged. The stdout table:

    req-1  2.55 s  36 jobs  8.1% lane-max  28.6 tok/s  p50 16.1 ms

`report --correlated` renders the same per-request table appended to
the trace summary.

A full offline walkthrough exists in `tests/test_correlate.py`
against the paired fixtures (`tests/fixtures/ma2-*` copied from
`npu-campaign/baseline/`, where the capture notes live).

## Development

Python ≥3.12, stdlib-only runtime; pytest is the sole dev dependency.

    pip install -e .[dev]
    pytest

All tests run offline against `tests/fixtures/` — no root, no
`/sys/kernel/tracing`, no `/dev/accel*`, no network. The binary
`trace.dat` is never committed; only the text report fixture.

## DoD reference

See `npu-campaign/SPEC.md` §A.1/A.2 and
`npu-campaign/tasks/MA1-TASKS.md` (M-A1 gate) /
`MA2-TASKS.md` (M-A2 correlation gate).

## Non-goals (v1, SPEC A.2)

No TUI/top view, no streaming `trace_pipe` stat mode, no eBPF, no
localhost HTTP-reverse-proxy correlation.
