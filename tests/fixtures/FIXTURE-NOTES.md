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
- CAND-1 split anchors (computed once from this fixture, see
  tests/test_report.py): 857 complete (run+sent+fence), 2 no-fence
  (run+sent, no fence), 0 anomaly (fence without sent). Submit
  (run→sent) p50/max = 0.023 / 0.071 ms; device (sent→fence)
  p50/p95/max = 15.698 / 17.760 / 18.145 ms (nearest-rank).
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

All process identifiers in fixtures are synthetic: original host
PIDs (hwctx/flm/lemond/kworker classes) were remapped into the
synthetic 200xxx space, and the journal hostname was replaced with
"host". Golden counts and durations are unchanged.

## Timezone pin (conftest.py)

Journal fixtures carry naive local timestamps recorded in UTC-5.
tests/conftest.py pins TZ="XXX5" (POSIX, UTC-5, no DST) for the
whole suite so journal-wall interpretation is deterministic on any
runner; the suite is verified TZ-independent.

## Timezone provenance (v0.4.1 note)

The ma2-* journal fixtures carry naive local timestamps captured on
the host running **America/Guayaquil** (fixed UTC-5, no DST). The
suite pins POSIX `TZ=XXX5`, which is likewise UTC-5 (POSIX offsets
run west-positive), so containment anchors are offset-exact. Zone
identity matters for DST semantics even where offsets coincide; any
fixture re-capture should restate this line for the new host.

## CAND-2 synthetic bound-classification anchors (tests/test_bounds.py,
   tests/test_report.py)

No new capture fixture is added: CAND-2 tests construct synthetic
events/metadata in-memory (the gemma3-1b numbers in docs/CAND2-SPEC.md
are illustrative placeholders, not anchors). Pinned synthetic values:

- Trimodal clusterer shape (observed 0–5 / 10–15 / 40–60 ms bands):
  bands `[0.5,1,2,3,4,5]`, `[10..15]`, `[40..60 step 2]` -> 3 clusters,
  medians 2.5 / 12.5 / 50.0 ms (n=23).
- Report fixture metadata (`cand2-synthetic`), three gemv layers with
  `dtype_bytes=1` and (n,k) = (100000,2000)/(100000,6000)/(100000,25000)
  -> layer bytes 200M/600M/2.5G (sum 3.3G; blob 3,300,000,000, ratio
  1.0); DRAM floors at BW 50 GB/s = 4.0 / 12.0 / 50.0 ms.
- Synthetic trace device brackets (5 samples per band):
  medians 4.80 / 15.60 / 55.00 ms -> R_mem 1.20 / 1.30 / 1.10, all
  DRAM-binding, verdict H1 (100% matched time, R̄ 1.1477).
- tok/s anchor: predicted 1000/(4+12+50) = 15.1515; observed 14.0 ->
  ratio 1.082 (within 2× gate); observed 1.0 -> ratio 15.15 (withheld,
  exit 0).
