# E4 spec — per-token job-phase decomposition

*Status: implemented (2026-12-20) — stage 2 done (real gemma3-1b +
qwen3.5-4b traces, verdicts recorded in `benchmarks/RESULTS.md`);
stage-5 corrections applied (per-request `cycle_ms` bug fixed +
speed root cause corrected to server concurrency, see RESULTS.md
correction note). DoD items still open: DoD 4 (FLM blob
denominator — not weighed, carried as open with the upstream ask
pending) and stage-5 re-review of the corrected record (DoD 3/5
sign-off). Origin: xdna-trace
strategist test — blind arm D (GLM tier) proposed E4 as its top
mechanism-level experiment (`docs/SPARK-PACKET/arm-d-glm-blind.md`,
§1/§4); all five test arms converged on phase decomposition as the
decisive next measurement. Goal mapping: **Goal 3** (durable tool
capability), serving **Goal 1** (upstream FOSS contribution — the
measurement decides which upstream venue the evidence targets).*

## What we're building (and for whom)

**What:** an opt-in post-processing analysis in `xdna-trace report`
(`--phases`) that decomposes decode-phase jobs into per-token
cycles and reports each cycle position's share of time, plus the
firmware mailbox bracket share. No new capture, no new tracepoints,
no model/runtime changes — E4 reads traces the tool already
produces.

**For whom:** (1) the xdna-trace operator investigating "why is
NPU decode slow" on their own machine; (2) an upstream maintainer
(driver or FLM/Lemonade) receiving a trace-backed report instead of
a vague "tokens are slow" complaint.

**End-user gain:** today `report` answers *how busy* the NPU was
(aggregate busy%, jobs, p50 latency). E4 answers *where the time
goes inside each token* — which job species, or the firmware
round-trip, eats the cycle — in one command over an existing
trace. That attribution is the difference between filing a useful
upstream report and filing a vibes-based one.

**Questions E4 must answer** (restating H1/H2 as explicit questions):

- Q1. Within one decode token's ~3 jobs, which position(s) dominate
  duration, and by how much?
- Q2. How much of the cycle is the firmware mailbox bracket
  (`set_tail` → IRQ → `rx_worker`) vs kernel-visible job run time?
- Q3. Does the dominant cost scale with model weight bytes
  (gemma3-1b vs qwen3-4b cross-check) or is it size-invariant?
- Q4. Given Q1–Q3, which upstream venue owns the fix: FLM runtime
  (batching/spec-decode) or driver/firmware?

## Traceability — vision to routing (anti-divergence)

```
VISION Goal 3 (xdna-trace capability set)
  └─ Problem: counters (busy%, nvtop) cannot distinguish H1 vs H2
       └─ Capability: `report --phases` per-token decomposition (E4)
            └─ Evidence: Q1–Q4 answered on real gemma3-1b/qwen3-4b traces
                 └─ Routing: Goal 1 upstream venue chosen by data
                      (FLM runtime batching/spec-decode  vs  driver/firmware)
```

Feature rationale, in one sentence (the through-line — quote this
in PR descriptions and test reports): **we are building `--phases`
because it adds the capability to address the problem of counters
not distinguishing H1 from H2, which lets us run the tests to
gather data that helps us choose the correct FOSS routing.**

Anti-divergence rule: any scope addition during implementation must
map to Q1–Q4 / H1–H2 above or it is out of scope for E4. Ideas that
serve a different goal (e.g. per-token energy, decode optimization,
new capture paths) are already Non-goals (§Non-goals) and belong in
separate specs — the through-line above is the arbiter.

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

Resolved by fixture during implementation (stage 1 of the
capability test plan); the thresholds below are the implemented
decisions and are asserted in `tests/test_phases.py` — they were
NOT tuned to make a fixture pass:

1. **Prefill/decode separation:** the span-inclusive v1 is NOT
   acceptable — a 208-job prefill burst drops position purity to
   ~59% (< the 90% gate), so the burst is excluded operationally:
   leading jobs whose `op` differs from the window's modal op are
   dropped before ordinal grouping when purity-with-burst < 90%
   (`decode_window`). Mode label discloses the path: `ordinal-mod`
   (clean or burst-excluded) vs `span-inclusive-ordinal` (burst
   present but retained). A correlate-supplied prefill estimate,
   when one exists, takes precedence.
2. **Cycle-purity gate:** 90% (`phases.PURITY_GATE`), matching the
   spec's suggested threshold; fixture shows a pure 3-job cycle at
   1.00 and burst-contaminated window at 0.59 -> excluded.
3. **`op` variance within a cycle:** in the fixtures, decode-cycle
   ops are constant per position and distinct from prefill ops —
   `op` is used as the purity signal only, never as a grouping key.
   Grouping stays ordinal (pos = index mod k).

Additionally resolved: SSE per-token boundaries are not implementable
in v1 — `correlate`'s merged JSON carries `completion_tokens` but no
per-chunk timestamps, and E4 adds no capture. The reported mode is
therefore always an ordinal variant in v1; `sse-token-boundaries`
remains a documented future mode. Fixture evidence: the fixture
suite recovers position dominance (median 10x, share ~83%), firmware
dominance (2 ms bracket vs 1 ms jobs, 66% of cycle), drift
(607/200 tokens -> k=3, residual 7, unequal position counts), and
ambiguity blocking (contested rx_worker -> `inconclusive`, H2
withheld). Status: **implemented (stage 1)**; stages 2–5 (real
gemma3-1b/qwen3-4b traces, blob weighing, routing verdict, review)
are pending and gated on this stage — no dominance verdict is
recorded from synthetic data alone (explicit NOT-done criterion).

Stage-2 revisions (2026-12-20, from the first real capture — fixtures
updated to the real event shapes, thresholds NOT touched):

1. **7.3.9 mbox channel pairing fixed at both layers.** Real
   7.3.9 `mbox_irq_handle`/`mbox_rx_worker` lines carry ONLY the bare
   channel (`"%s.%d"` fmt); parse.py had filed them under
   `args.detail`, so `firmware_brackets()` found zero candidates and
   the bracket was null. `parse_fields` now normalizes the channel-only
   fmt to `args.channel`; `firmware_brackets` ALSO accepts the bare
   channel from `args.detail`, because capture JSON is already parsed
   — `report` never re-runs `parse_fields` on it, so the normalization
   at the bracket layer is what makes existing captures runnable
   without a re-capture. Fixture tests cover both shapes plus
   ambiguity-withheld under the 7.3.9 shape.
2. **Decode window is per-request, with a three-gate prefill rule.**
   The global min/max span mixed every request's prefill into one
   window (jobs/token 4.99, uniform verdict). `decompose` now takes
   per-request correlate spans (`request_spans_us`), runs the prefill
   exclusion inside each request, and resets the cycle ordinal at each
   request boundary. Gates, in order (PREFILL_RULE, disclosed in the
   output): op-purity (unchanged), lane-purity (NEW: leading
   non-modal-hwctx run when the modal-lane fraction < PURITY_GATE —
   the real capture runs prefill on its own hwctx lane with op
   constant and per-job durations scattered), duration-cadence
   (leading sub-median-duration run). Failure modes are disclosed as
   the `span-inclusive-ordinal` mode label when nothing is excluded;
   unexcluded per-request windows are ALWAYS labeled span-inclusive
   (each request span contains a prompt, so prefill is present even
   if undetected). `incomplete_pairs` counts runs with no signaling
   fence at all — window-excluded complete pairs are deliberate
   omissions, not incomplete.
3. **`fmt_phases` implemented.** The human-format renderer was
   referenced by `report.py` but never defined (committed stage-1
   latent bug); any human `--phases` run would have NameError'd.

## Stage 2 record — Goal 2 leg (reference case), 2026-12-20

Command (operator-local state dir, referenced by name only, never
committed):

```bash
xdna-trace report e4capture3.json --phases \
    --correlated e4capture3.correlated-tokens.json
```

Capture: 210,960 events; 30 correlated requests; 3,523 completion
tokens (SSE chunk-count proxy, input as-is); 17,580 job pairs on two
hwctx lanes; kernel 7.3.9 mailbox fmts.

Result (pre-registered thresholds applied unchanged):

- Decode window: 11,802 jobs after per-request prefill exclusion
  (5,778 leading minority-lane jobs excluded; modal-lane purity 1.0);
  k=3; jobs/token 3.35 (decode-only; the pre-window figure was 4.99);
  residual 1,233 reported, positions not equalized; incomplete pairs 0.
- Q1: positions are strongly unequal — pos 0 median 9.28 ms (8.7% of
  cycle), pos 1 median 41.19 ms (38.3%), pos 2 median 57.12 ms
  (53.0%). Per the pre-registered rule (median >= 2x the others'
  median AND share >= 50%): **dominance = position-2** (57.12 >=
  2 x 25.24; 53.0% >= 50%).
- Q2: firmware bracket (set_tail -> IRQ -> rx_worker, temporal-nearest
  on channel) median 9.26 ms = 10.0% of the cycle — below both H2
  conditions (bracket median < 9.28 ms position median is marginal:
  9.26 < 9.28; share 10.0% << 50%). Firmware is NOT the dominant cost
  on this workload. ambiguous = 3,930 of 17,580 brackets (two pending
  set_tails on one channel when the rx arrives) — counted, and it
  would have withheld an H2 verdict had H2 fired; it does not affect
  the H1 branch.
- Caveats, stated rather than resolved: single workload/model (the
  Goal 1 controlled gemma3-1b/qwen3-4b leg is still pending, so this
  is NOT the Q3/Q4 routing verdict); completion_tokens are an SSE
  chunk-count proxy; the lane-purity gate interprets the leading
  minority-lane burst as prefill (the decode-only jobs/token landing
  at 3.35, near the independently known ~3.03, is the supporting
  evidence, not proof); stage 3 (blob weighing) and stage 5
  (independent review) not started.

Stage-5 corrections (2026-12-20, from the independent reviewer):
(1) `decompose` computed `cycle_ms` over the whole multi-request
wall-clock window, so inter-request idle gaps diluted
`bracket_share_pct` (qwen 10.0%, gemma 14.5% as first recorded).
Fixed: cycle time is the sum of per-request decode spans divided by
tokens; single-window inputs are arithmetically unchanged; a
regression fixture (two requests with a long idle gap) pins it.
Post-fix shares: qwen 12.0%, gemma 23.4%; dominance verdicts
unchanged. (2) The recorded decode-speed root cause was corrected:
the Dec 19 slowdown was two concurrent drive runs queueing on the
serialized flm-server (overlap 47.5-59.1 s/msg vs solo tail
10.6-12.2 s/msg at the same 585-586 jobs/msg), NOT prompt length;
see `benchmarks/RESULTS.md`. Firmware pairing LIFO/ambiguity
behavior is unchanged (documented limitation stands: temporal-
nearest on channel cannot disambiguate a contested rx_worker).

## Definition of Done

E4 is done when ALL of the following hold — partially done is not
done, and each item is verifiable from the repo alone:

1. **Built:** `src/xdna_trace/phases.py` + `report --phases`
   implemented per the output contract; default `report` output
   byte-identical (existing suite green, no capture-path changes).
2. **Proven in fixtures:** every §Tests case passes offline,
   including the dominance-recovery and ambiguity-counting cases
   (no hardware required to re-run).
3. **Run on real evidence:** E4 executed on existing gemma3-1b-FLM
   and qwen3-4b decode traces; dominance verdict (or honest
   `inconclusive`) recorded with protocol, n, and caveats in
   `benchmarks/RESULTS.md` style.
4. **Denominator closed or waived:** FLM blob weights weighed and
   recorded (bytes/token), OR explicitly carried as still-open
   with the upstream ask stated — never silently assumed.
5. **Upstream-ready:** the evidence package (traces + methodology +
   verdict) is reproducible from this repo alone, so an upstream
   maintainer could act on it without private context (Goal 1).
6. **Documented:** CHANGELOG entry; `README.md` usage section;
   this spec's status updated to implemented with the verdict.

Explicitly NOT done criteria: a dominance verdict asserted from a
single model, from synthetic data only, or with ambiguous firmware
pairing glossed over — any of those is a failed implementation,
however green the tests.

## Post-build capability test plan

Run in order after implementation; each stage gates the next.

1. **Unit/fixture gate (offline, CI-safe):** full §Tests fixture
   suite + existing test suite. Must show: known-cycle dominance
   recovered, firmware dominance recovered, drift/ambiguity/degenerate
   cases behave per contract, default `report` output unchanged.
   *Fail = stop, fix, re-run. No real-trace claims before this passes.*
2. **Real-trace gate (operator machine) — two legs, not one:**
   - **Goal 1 leg (controlled):** gemma3-1b-FLM vs qwen3-4b decode
     traces with known completion tokens (existing bench_matrix
     pattern). Answers Q1–Q3 for upstream routing.
   - **Goal 2 leg (reference case):** the mail-agent bounded-proton
     sanitized set (30 hash-named files, operator-local state dir —
     referenced by hash/count only in this repo, never committed)
     replayed through lemond under `record` + `correlate`.
     Answers Q1/Q2 on the real T4-shaped workload.
   ```bash
   xdna-trace report <decode trace>.json --phases \
       --correlated <merged>.json --json > e4-<leg>.json
   ```
   Check Q1/Q2 from each output (positions table + firmware bracket
   + pairing mode + ambiguous count). Record mode
   (`sse-token-boundaries` preferred; ordinal fallback labeled).

   *Provenance status (2026-12-20, metadata-only check):* a Dec 19
   capture in mail-agent (`xdna-trace-20261219-061301`, window
   06:13–06:49) envelops that run's output production (06:25–06:44,
   30 files) — strong circumstantial linkage, but NO correlated
   JSON and NO journal/SSE was found for it, so it cannot yet feed
   E4 (no completion tokens → no decode window). Its mbox events do
   carry `id`/`opcode`. The 05:37 capture is empty; the 05:41
   capture ends before the sanitized set existed (different
   workload). Stage 2 therefore starts with provenance recovery
   (locate the lemond journal) or a fresh operator capture with
   correlate inputs saved — not with `--phases` on faith.
3. **Scaling gate (Q3):** weigh FLM blobs (`du -b`, sha256 recorded);
   compare dominant-position duration vs weight bytes across the two
   models. H1 predicts scaling; H2 predicts invariance. Quant-format
   caveat (FLM undisclosed) stated beside any conclusion.
4. **Routing gate (Q4):** apply the pre-registered §Decision rule
   unchanged; write the verdict + evidence summary into
   `benchmarks/RESULTS.md` (protocol, n, caveats) and update this
   spec's status. `inconclusive` is a valid, recordable outcome.
5. **Independent review:** read-only reviewer (separate agent/human)
   re-derives the verdict from the two `--json` outputs + RESULTS
   entry before any upstream filing. Disagreement = unresolved,
   not shipped.

Capability is considered *tested* only when stages 1–5 are recorded
in the repo (commands, outputs, verdict) — "it ran on my machine"
without artifacts does not count.
