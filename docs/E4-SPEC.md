# E4 spec — per-token job-phase decomposition

*Status: SPEC (2026-12-20), not yet implemented. Origin: xdna-trace
strategist test — blind arm D (GLM tier) proposed E4 as its top
mechanism-level experiment (`docs/SPARK-PACKET/arm-d-glm-blind.md`,
§1/§4); all five test arms converged on phase decomposition as the
decisive next measurement. Goal mapping: **Goal 3** (durable tool
capability), serving **Goal 1** (upstream FOSS contribution — the
measurement decides which upstream venue the evidence targets).*

## Problem

Decode on the XDNA NPU via FLM issues ~**3.03 jobs/token**
(mail-agent BACKLOG characterization, 2026-12-19: qwen3.5-4b at
14.3–14.8 tok/s, lanes ~96% occupied, no dispatch gaps). The
aggregate `jobs/token` says nothing about *what the jobs do*. Two
competing explanations fit current data:

- **H1 (weight-streaming):** one job species per token dominates
  cycle time and scales with model weight bytes → decode is
  memory-bandwidth-bound (upstream issue #629 Hypothesis B); the
  fix venue is runtime batching / spec-decode.
- **H2 (firmware pacing):** cycle time is dominated by fixed
  per-job firmware IPC round-trips (mailbox submission → IRQ →
  rx worker), invariant to model size → the upstream venue is the
  driver/firmware path, not the runtime.

Counters (nvtop, busy%) cannot distinguish H1 from H2 — both look
like "NPU busy". Only the trace can. E4 is the decomposition that
does.

## What E4 computes

For a decode-phase window, group complete job pairs into repeating
per-token cycles and report, per cycle position:

- job count, duration median/p95 (run → signaling fence),
- share of total cycle time,
- hwctx/lane mix and `op` mix (cycle-purity check),
- firmware bracket latency (below), where measurable.

Plus the aggregate decision inputs:

- `jobs_per_token` (E3, prerequisite): decode-phase jobs /
  completion tokens, from the correlated span.
- Dominance flags (pre-registered thresholds, §Decision rule).

## Inputs and pairing (existing machinery, no new capture)

All inputs already exist in the current pipeline:

- **Job pairs:** `xdna_job` instant events keyed by fence
  `(fence_ctx, fence_seqno)`; start = phase `"job run"`, end =
  phase `"signaling fence"` — the exact pairing `report.py` and
  `parse.py` already use. E4 reuses `summarize()`'s pairing; it
  adds grouping, not new parsing.
- **Cycle position:** jobs sorted by `run` timestamp within the
  decode window; position = ordinal mod *k*, where
  *k* = round(`jobs_per_token`) (the modal integer cycle length).
  Fractional drift (3.03, not 3.00) is handled by reporting
  *k*, the residual jobs, and per-position counts — never by
  silently forcing a clean multiple.
- **Token boundaries (preferred, when available):** if the
  correlate step captured an SSE stream (`adapters/sse_workload.py`),
  per-token timestamps delimit true cycles; ordinal grouping is
  the fallback for journal-only captures. The mode used is
  reported in the output — never hidden.
- **Firmware bracket:** `mbox_set_tail` → `mbox_irq_handle` →
  `mbox_rx_worker` on the same channel. Pairing rule: nearest
  unmatched `rx_worker` on the same channel after the `set_tail`.
  ⚠️ Kernel ≥7.3.9 dropped `id`/`opcode` from the mailbox print
  fmts (`tracepoints.EXPECTED_FMTS`: `"%s.%d"` only), so keyed
  pairing by message id is impossible on current kernels —
  temporal-nearest on channel is the rule, and ambiguity (multiple
  candidates within the window) is counted and reported, not
  resolved by guess.
- **Decode window:** correlated request span minus prefill. v1
  definition: jobs with `[run, end]` inside the span, excluding
  the initial prefill burst (jobs before the first decode-cycle
  cadence is established — operationalized as: exclude jobs whose
  start precedes the span start + prefill estimate from correlate
  when present; otherwise include-all and label the output
  `window: span-inclusive (prefill not excluded)`). Honest labels
  over silent precision.

## Output contract

Opt-in flag keeps the default `report` contract unchanged:

```
xdna-trace report TRACE.json --phases [--correlated MERGED.json]
```

Adds to the summary dict (and `--json` output):

```jsonc
"phase_decomposition": {
  "mode": "sse-token-boundaries | ordinal-mod | span-inclusive-ordinal",
  "k": 3, "jobs_per_token": 3.03, "tokens": 256, "decode_jobs": 776,
  "positions": [
    {"pos": 0, "jobs": 259, "dur_ms_median": ..., "dur_ms_p95": ...,
     "share_pct": ..., "hwctx": {"hwctx.200001.14": 259}, "op": {...}},
    ...
  ],
  "firmware": {"bracket_ms_median": ..., "bracket_share_pct": ...,
               "pairing": "temporal-nearest (channel)", "ambiguous": 0},
  "incomplete_pairs": 0,
  "dominance": "position-1 | firmware | uniform | inconclusive"
}
```

Human format: one line per position (`pos 1: 259 jobs, median
X ms, Y% of cycle`) plus a firmware line and the dominance flag.
All figures carry the existing honesty conventions: incomplete
pairs counted, never invented; empty/degenerate input → section
omitted with a note (the v0.6+ energy precedent).

## Decision rule (pre-registered)

Thresholds fixed *before* running on real traces (PROTOCOL
discipline — no post-hoc threshold shopping):

- **H1 (weight-streaming)** if one position's median duration
  ≥ 2× the median of the others **and** its share ≥ 50%.
  → Upstream venue: runtime batching/spec-decode (#629).
- **H2 (firmware pacing)** if the firmware bracket median
  ≥ position-median job duration, or bracket share ≥ 50% of
  cycle time. → Upstream venue: driver/firmware.
- **Uniform/inconclusive** otherwise → report the raw per-position
  table and say so. Forcing a verdict the data doesn't support is
  the failure mode this spec exists to prevent.

Cross-model confirmation (Goal 1 evidence package): run E4+E3 on
both `gemma3-1b-FLM` and `qwen3-4b` traces. H1 predicts the
dominant position's duration scales with weight bytes (modulo the
quant caveat — FLM quant undisclosed, see arm D §2); H2 predicts
it doesn't. Weighing the on-disk FLM blobs supplies the missing
bytes/token denominator.

## Implementation plan

1. **New module `src/xdna_trace/phases.py`** — pure functions over
   the event list `report.summarize()` already extracts:
   `decode_window()`, `cycle_positions()`, `firmware_brackets()`,
   `decompose()`. Stdlib only, no I/O.
2. **`report.py`** — `summarize(..., phases=False,
   completion_tokens=None)`; section added only when requested
   and computable. Existing output is byte-identical by default.
3. **`cli.py`** — `--phases` flag on `report`; `--correlated`
   already supplies `completion_tokens` per request.
4. **No changes** to `record`, `parse`, `tracepoints`, `correlate`
   capture paths. E4 is post-processing, like `report` itself.

## Tests (offline fixtures only — Goal 3 acceptance)

Synthetic Chrome-Trace fixtures (no hardware in CI):

- Known 3-job cycle with position 1 at 10× duration →
  dominance = `position-1`, shares within tolerance.
- Uniform 3-job cycle + long mailbox brackets → dominance =
  `firmware`.
- Fractional jobs/token (3.03 drift) → residual jobs reported,
  positions not silently equalized.
- Ambiguous firmware pairing (7.3.9-style channel-only mbox
  events) → counted in `ambiguous`, H2 not asserted.
- Degenerate inputs (no complete pairs, <2 tokens, missing
  correlate) → section omitted with note, exit codes unchanged.
- Regression: default `report` output unchanged (existing suite).

## Non-goals

- No token reconstruction without correlate/SSE ground truth.
- No per-token energy (250 ms power sampling ≫ 7 ms job windows;
  already documented as refused-by-design in v0.6).
- No decode optimization of any kind — E4 measures; it does not
  fix. (VISION.md guardrail.)
- No new capture paths, tracepoints, or privileges.

## Open questions for implementation

1. Prefill/decode separation precision: is the span-inclusive
   v1 acceptable for the two-model cross-check, or does the
   prefill burst (208-job quanta) contaminate position 0?
   *Resolve by fixture: prefill burst + decode cycles → check
   position purity; exclude burst if purity < 90%.*
2. Cycle-purity gate threshold: per-position hwctx/op mix
   consistency ≥ 90% to trust ordinal grouping? *Fixture-driven.*
3. Does `op` vary within a cycle (prefill uses distinct ops)?
   *Check against existing fixtures before finalizing grouping.*

## Acceptance

- [ ] `phases.py` + `report --phases` implemented per contract.
- [ ] Fixture tests above pass; default output unchanged.
- [ ] E4 run on existing gemma3-1b/qwen3-4b decode traces;
      dominance verdict recorded with protocol + caveats in
      `benchmarks/RESULTS.md` style.
- [ ] FLM blob weights recorded (bytes/token denominator closed
      or explicitly still-open).
- [ ] CHANGELOG entry; docs updated (`README.md` usage section).
