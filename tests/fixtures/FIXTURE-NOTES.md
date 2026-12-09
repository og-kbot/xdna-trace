# Fixture: trace-cmd-report-1b-demo.txt

Seed fixture for `xdna-trace` offline tests (SPEC A.1.6). Raw
`trace-cmd report` text output; the JSON export
(`xdna-trace-1b-demo.json`) was generated from an earlier capture of
the same workload class.

## Capture metadata

- Date: 2026-12-05
- Host: T16 Krackan, NPU5 `1022:17f0`, in-tree `amdxdna` 0.10.0
- Kernel: 7.3.6-arch1-2; trace-cmd 3.4.0
- Capture method: `trace-cmd start -e amdxdna` → workload →
  `trace-cmd stop` → `trace-cmd extract -o trace.dat` →
  `trace-cmd report`. (Direct `trace-cmd record` + SIGINT produced an
  eventless dat on trace-cmd 3.4.0 — `record`'s enable/flush under
  SIGINT is unreliable here; the start/stop/extract path is the
  verified pattern. Task 2 must use it.)
- Workload: `gemma3-1b-FLM` (flm:npu) streaming completion, 900
  max_tokens, via Lemonade `/v1/chat/completions` (port 13305).
  Trace window ≈ 6 s of active decode.

## Event counts (regression anchors)

- `xdna_job`: 3432 (857 complete job run→complete pairs → 857 bars)
- `mbox_set_tail` 859 / `mbox_rx_worker` 856 / `mbox_set_head` 857
- `mbox_irq_handle`: 16
- `amdxdna_debug_point`: 2575 — **NOT parsed by the prototype** (its
  prefix filter matches `xdna_*`/`mbox_*`, not `amdxdna_*`). The
  debug_point events carry job received / pushed lifecycle from
  `flm-real` userspace context. v0.2 must either parse them or count
  them explicitly; the capability probe (A.1.5) exists precisely
  because this tracepoint class evolves.
- Prototype export from this fixture: 6877 parsed events.

## Notes for the build agent

- Tracepoint enable state before/after capture verified all-zero
  (restored via `trace-cmd reset -e amdxdna`).
- Do not commit the 6 MB binary `trace.dat`; the text dump is the
  fixture. Regenerate on-host if needed.
- hwctx PIDs in this capture: `hwctx.200001.*` (lemond's FLM child
  process).

## Synthetic identifiers (v0.4.0 privacy scrub)

All process identifiers in fixtures are synthetic: original host PIDs
were remapped (hwctx/flm 420xxx/455xxx -> 200001/200002, lemond
200101 -> 200101, kworker 200102 -> 200102) and the journal hostname
was replaced with "host". Golden counts and durations are unchanged.
