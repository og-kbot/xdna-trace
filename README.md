# xdna-trace

Capture and analyze amdxdna NPU kernel tracepoints: `trace-cmd
start/stop/extract` capture wrapper plus a `trace-cmd report` text
parser exporting Chrome Trace JSON (opens in ui.perfetto.dev).

What this is and isn't (vs. nvtop and friends): see
[docs/POSITIONING.md](docs/POSITIONING.md). Short version: profiler
and evidence generator, not a live monitor.

## Usage

    xdna-trace record [--duration S | -- CMD...] [-o PREFIX]
    xdna-trace report [TRACE.json] [--json]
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
  fields as one JSON object.
- `probe` checks tracepoint availability/drift (live host only).

## Development

Python ≥3.12, stdlib-only runtime; pytest is the sole dev dependency.

    pip install -e .[dev]
    pytest

All tests run offline against `tests/fixtures/` — no root, no
`/sys/kernel/tracing`, no `/dev/accel*`, no network. The binary
`trace.dat` is never committed; only the text report fixture.

## DoD reference

See `npu-campaign/SPEC.md` §A.1/A.2 and
`npu-campaign/tasks/MA1-TASKS.md` (M-A1 gate).

## Non-goals (v1, SPEC A.2)

No TUI/top view, no streaming `trace_pipe` stat mode, no eBPF, no
localhost HTTP-reverse-proxy correlation.
