# Design archive (verbatim per-feature specs)

This file is an **archive** of the original per-feature specs (E4,
FRAME, CAND1, CAND2), preserved verbatim. It is no longer where new
decisions are recorded — those go to `docs/adr/`, one short record
each, append-only:

- ADR 0001 — why this archive exists, and the ADR rule
- ADR 0002 — E4 phase attribution (thresholds, cycle rules)
- ADR 0003 — Frame capture disclosure
- ADR 0004 — CAND1 submit/device split
- ADR 0005 — CAND2 bound classification (aggregate verdict)
- ADR 0006 — Capture integrity (clock calibration, locking)

Code and tests cite sections here (§E4, §FRAME, §CAND1, §CAND2) as
design authority for the shipped behavior; those anchors are kept
stable on purpose. Content below is preserved verbatim from the
original per-feature specs (git history: docs/E4-SPEC.md,
docs/FRAME-SPEC.md, docs/CAND1-SPEC.md, docs/CAND2-SPEC.md).
Do not edit the body; supersede with an ADR instead.

---

## E4 — Phase attribution (exec brackets, sent-to-device split, de-queued)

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

---
## FRAME — Capture disclosure format

*Status: implemented (2026-12-21). Deviation from draft: `device_name`
(marketing string) replaced by `pci_id` read from sysfs — an honest
fact the platform actually exposes, not a guess; the NPU clock line is
a HARD feature per operator decision: computed strictly from the
sidecar, its absence disclosed with the reason, never silently
omitted (test-asserted both ways). Origin: FURTHER_READING.md
synthesis, item 1 —
adopt the benchmark-literature disclosure discipline (AIEHalide PACT '26
protocol; SC26 VLIW poster's "peak without the memory story is marketing")
for the reports xdna-trace already produces. Goal mapping: **Goal 3**
(durable tool capability) and **Goal 1** (upstream evidence that answers
maintainers' questions before they ask).*

## Problem

`report` today prints numbers without their frame:

```
NPU busy:           161.3%  (job run->signaling-fence pairs / window; aggregate, lanes below)
  lane hwctx.200001.15: 68.8%  (254 jobs)
```

68.8% of *what*? The definition is partially in the parenthetical, but the
capture conditions are nowhere: what kernel/driver/firmware produced it,
what clock the NPU ran at during the window, what the trace window was,
whether events were dropped, which tracepoints were enabled. A maintainer
reading this in a dri-devel issue six months from now must ask each of
those questions; the data to answer most of them is already captured or
one ioctl away — it is just not *stated*.

Principle (matches E4's ethos, restated for reporting): **disclose, never
hide, never invent.** A frame field the capture cannot provide is printed
as absent, with the reason — not omitted silently, not fabricated.

## Design

Two parts. Part A (record-side): write a `frame` block into the trace JSON
at capture time — the fixed facts of the capture. Part B (report-side):
render the frame plus capture-derived statistics in text and `--json`,
from the same dict (no text/JSON drift).

### Part A: `record` writes `frame` (v1 schema)

`record` adds a top-level `"frame"` key to `PREFIX.json`, sibling of the
existing `"clock"` key:

```json
{
  "frame_version": 1,
  "tool_version": "0.8.x",            // xdna-trace.__version__
  "kernel": "6.14.5-arch1-1",         // os.uname().release
  "trace_cmd": "3.4.0",               // reuse doctor's _trace_cmd_version
  "accel_device": "/dev/accel/accel0",
  "pci_id": "0x1022:0x17f0",          // sysfs vendor+device, honest fact
  "fw_version": "1.0.0.x",            // sysfs fw_version; null if not exposed
  "tracepoints_enabled": ["amdxdna:xdna_job", "amdxdna:..."],
  "power_sampling": {"interval_ms": 250, "present": true}
}
```

Field rules:

- **Tracepoints** come verbatim from the enable-state snapshot the tool
  already writes (`PREFIX.tracepoint-state.txt` source) — the enabled
  set, not the full available set.
- **`pci_id` / `fw_version`** are sysfs reads (bounded); null when the
  kernel exposes nothing. No marketing names — a PCI id is a fact, a
  string like "Ryzen AI 7 350" is an inference.
- **No hostname, no username.** The privacy section of the README already
  flags identifiers; the frame adds only platform facts needed to
  interpret a utilization number. (CPU model is published in every
  benchmark doc in this repo; it stays.)
- **Old traces** (no `frame` key): consumers disclose
  `"frame": null`. Upgrade-on-capture only; no backfill, ever.

### Part B: `report` renders the frame

New `Frame:` section, first in the text output (before the busy lines),
so every number below it is read inside the frame. JSON gets a
`"frame"` object with the same content — both rendered from one
summary-dict entry.

```
Frame:              tool 0.8.x | kernel 6.14.5 | trace-cmd 3.4.0
                    device /dev/accel/accel0 (Ryzen AI 7 350), fw n/a
                    tracepoints: amdxdna:xdna_job +1 more
                    clock offset: trace_marker, drift 446 ms
                    NPU clk over window: p10/p50/p90 1200/1250/1300 MHz
                      (281 sidecar samples @ 250 ms)
                    Definitions: busy = sum(job run→fence) / window
                      (aggregate, lanes overlap); per-lane = interval-union
                      per hwctx (≤100%); latency = per-job; percentiles
                      nearest-rank. Event-derived, NOT FLOPs-vs-peak.
```

Rules per line:

- **Clock disclosure is HARD** (operator decision 2026-12-21): when
  the sidecar yields clock samples, p10/p50/p90 nearest-rank over the
  `npu_clk_mhz` grid, sample count included; the strictness matches
  the hostile-input posture (non-numeric clock values fail the
  sidecar load, same as power_mw). Absence is disclosed WITH the
  reason — `no power sidecar for this capture — clock not sampled`
  vs `power sidecar present but yielded no NPU clock samples` — and
  both paths are fixture-tested. Exit code stays 0 either way: the
  capture is valid evidence, the disclosure is the point.
- **Drift** comes from the existing `clock` dict (`drift_ns`), labeled
  with its `offset_source`. This is load-bearing for correlate joins;
  surfacing it in report costs nothing and catches mis-joined traces.
- **Definitions** are one fixed string, defined once as a module
  constant next to `BUSY_WINDOW_NOTE` and used by both text and JSON
  renderers (DRY — the note and the number cannot drift apart).
  The "event-derived, NOT FLOPs-vs-peak" clause is deliberate: trace
  events carry durations, not MAC counts — a %-of-peak figure is not
  computable from trace data, period. (Erratum, 2026-12-27: an earlier
  draft justified the refusal via "XDNA2 grid config is not public";
  the AIEHalide PACT '26 paper §5.1 publishes the grid — 4×8 = 32
  tiles, 512 int8 MACs/cycle — and computes peaks from it, so that
  rationale was wrong. The missing-FLOPs reason above is the real
  one. Also corrected: the paper runs 16 of 20 XDNA cores — 4×4 of
  the 4×5 array, one shim tile unavailable — not "16 of 32".)
- **E4 / correlate sections** keep their own disclosures (already
  implemented); the frame is the shared header, not a replacement.

### Non-goals

- No metrology claims: power figures stay "single-host,
  driver-reported" per README; the frame does not change that wording.
- No cross-trace comparison logic, no normalization of busy% by clock.
  Disclosure only; interpretation stays with the reader.
- No new capture lane, no hardware trace unit work (FURTHER_READING
  item 2, explicitly deferred).

## Acceptance

1. Fresh capture on the NPU host → `report` prints the full frame;
   `--json` contains the same facts under "frame". ✅ (test_frame_capture_rendered_verbatim)
2. Fixture traces without a `frame` key (existing corpus) →
   "frame": null, disclosed line, exit 0. ✅ (test_frame_absent_old_trace_disclosed)
3. Clock stats strict + tested; sidecar absent vs empty-clock sidecar
   disclose DIFFERENT reasons, exit 0 both ways. ✅ (test_frame_clock_scattered_values,
   test_frame_clock_absence_disclosed_with_reason)
4. Text and `--json` render from the same dict — one definition
   constant, no duplicated strings (grep-able). ✅ (test_frame_definitions_shared_constant)
5. Fixture with `frame` v1 incl. known-null fields — parser tolerant
   of nulls. ✅ (render "n/a" path)
6. No hostname/username anywhere in the frame (test asserts absence).
   ✅ (test_frame_no_hostname_no_username)

Implementation map: record.build_capture_frame() → trace["frame"];
report.build_frame()/fmt_frame()/DEFINITIONS_NOTE;
power.load_sidecar() third return element + power.clock_stats();
spans.nearest_rank() (shared percentile definition). Tests:
tests/test_report.py frame section; invocation contract updated in
tests/test_record.py (6 trace-cmd invocations).

---
## CAND1 — Submit/device latency split

*Status: implemented (2026-12-27; commit 8ec5454, glm-5.4 review
approved-with-nits, nits fixed in-session same day). Amendment from
review: two stray pair classes the spec originally left uncounted —
sent+fence WITHOUT run (capture opened mid-job) and run WITHOUT sent
in a sent-bearing trace (dropped event) — are now counted and
disclosed (`n_no_run`, `n_run_only`); JSON gains `anomaly_note`
(null when zero). All other review nits fixed (docstring wording,
README example, zero-complete test). Backlog ref:
docs/BACKLOG.md CAND-1 (SHIPPED). Evidence: docs/LITERATURE-
NOTES.md §[7] + docs/HARVEST-DIFF.md §2 (pass-B-only semantics,
adopted); emission facts re-verified against torvalds/linux master
drivers/accel/amdxdna/aie2_ctx.c (file:line cites below are from the
fetched master copy, /tmp/harvest-b/A5_ctx.c, 2026-12-27).*

## Pass-B semantics (baked in, verified against source)

These driver behaviors define what the split is allowed to claim:

1. **`sent to device` is attempted-submit, not acceptance.** It is
   emitted on the unconditional `out:` path of `aie2_sched_job_run`
   (aie2_ctx.c L468), *including* when the firmware post failed
   (`if (ret)` at L453 → fence becomes `ERR_PTR(ret)`, job put, no
   signal ever comes). A submitted job therefore always has run+sent;
   only successful submits acquire a `signaling fence`.
2. **`signaling fence` is handler-entry, not completion instant.** It
   fires in `aie2_sched_notify` (L232) BEFORE `dma_fence_signal(fence)`
   (L237) — the response-handler path, microseconds ahead of the actual
   fence signal. Fine for bracket purposes; must not be described as
   "completion".
3. **`job free` op is lossy** (L480, forced `DEFAULT_IO`; `drv_cmd` may
   already be freed). Command type is not recoverable at free; nothing
   in this split infers anything from free-time op.
4. **No-fence jobs are ambiguous by construction**: run+sent without a
   signaling fence means EITHER failed submit OR capture ended before
   completion (trace truncation). These are indistinguishable from the
   trace and are counted + disclosed, never attributed device time,
   never silently dropped.

## Problem

`report`'s latency line (run→fence per job) conflates two very different
costs: how long the driver took to hand the job to firmware
(run→sent-to-device: host-side submission cost — channel checks, execbuf
construction, mailbox write), and how long the firmware+device took to
finish it (sent-to-device→signaling fence: the entire device-side life
of the job). A slow token today cannot be blamed: "16 ms p50" might be
a driver-queue stall (host problem) or device execution (NPU problem).
The kernel already emits both boundary events; our parser already
captures them into the trace JSON (parse.py stores every xdna_job
instant with its phase label); only `report` arithmetic is missing.

## Design

### Pairing (report.py `job_pairs` extension)

Keep the existing fence-keyed pairing (one definition, never forked).
Each pair dict additionally records `sent_ts` when a `sent to device`
phase exists for the same fence key. Three pair classes result:

- **complete**: run + sent + fence → submit bracket (run→sent) and
  device bracket (sent→fence) both computable; submit + device ≈ the
  existing latency (within phase-emission ordering).
- **no_fence**: run + sent, no fence → counted under `n_no_fence`
  (disclosed ambiguity: failed submit vs truncated capture).
- **anomaly**: fence without sent (should not happen per the source;
  counted under `n_anomaly` if it ever does — disclosed, never hidden).
- **stray classes (review amendment)**: `n_no_run` = sent+fence without
  run (capture opened mid-job — head-side analogue of no_fence) and
  `n_run_only` = run without sent, in a sent-bearing trace (dropped
  event). Both counted and disclosed; neither attributes any time.

### Output contract

Text (new lines after the existing `Latency` line; busy/latency/energy
lines themselves UNCHANGED — the split is additive):

```
Split (complete jobs): submit p50/max 0.012/0.031 ms
                       device p50/p95/max 16.31/17.80/18.32 ms
No-fence jobs:         3  (failed submit or trace truncation — indistinguishable)
```

`--json` adds:

```json
"split": {
  "submit_ms":   {"p50": 0.012, "max": 0.031},
  "device_ms":   {"p50": 16.31, "p95": 17.80, "max": 18.32},
  "n_complete": 857, "n_no_fence": 3, "n_anomaly": 0,
  "n_no_run": 0, "n_run_only": 0, "anomaly_note": null
}
```

Percentiles nearest-rank (shared `spans.nearest_rank`). `n_no_fence > 0`
is a data property, not a warning: disclosed in text and JSON, exit code
unchanged. `n_anomaly > 0` prints the count plus a note ("fence without
sent-to-device — unexpected per driver source; report this trace").

### Definitions (DRY)

New module constant `SPLIT_DEFINITIONS_NOTE`, rendered adjacent to the
split lines and into the JSON `split` object:

```
submit = job run -> sent to device (attempted submit; unconditional
emission incl. error path, aie2_ctx.c L468); device = sent to device ->
signaling fence (handler entry, BEFORE dma_fence_signal, L232/L237);
no-fence jobs = failed submit OR trace truncation (indistinguishable)
```

Rendered from ONE constant by both text and `--json` (same rule as
FRAME-SPEC's DEFINITIONS_NOTE). The frame's definitions line is NOT
extended — the split carries its own note where it appears.

### Scope guards

- `correlate`, `--phases` (E4), energy integration: unchanged. E4's
  pairing consumes `job_pairs()` return; the added `sent_ts` key is
  additive and phases.py ignores unknown keys (verify in DoD).
- Old fixtures/captures whose parser output lacks `sent to device`
  events (e.g. pre-7.x kernels, if any fixture predates it): split
  section omitted entirely, disclosed note "no sent-to-device events in
  trace — split unavailable", exit 0. Never invented.
- Frame (FRAME-SPEC): untouched. CAND-3 (peak-basis line) stays a
  separate amendment.

## Acceptance (DoD)

1. Fixture anchors: submit/device percentiles computed once from the
   seed fixture and recorded in tests/test_report.py + tests/fixtures/
   FIXTURE-NOTES.md, hand-checkable like the existing busy/latency
   anchors.
2. Text and `--json` render from the same summary dict; one
   `SPLIT_DEFINITIONS_NOTE` constant (grep-able, no duplicated strings).
3. No-fence disclosure tested: fixture with a synthetic run+sent-no-
   fence job → count disclosed in both text and JSON, exit 0.
4. Anomaly path tested (synthetic fence-without-sent) → count + note.
5. Old-trace path tested (fixture without sent-to-device events) →
   section omitted + note, exit 0.
6. E4 `--phases` and correlate outputs byte-identical to pre-change on
   the existing fixture corpus (additive `sent_ts` key ignored).
7. README `report` section documents the new lines (test_docs_
   conformance still passes; >100% explanation window intact).
8. No new capture requirements, no new privileges, no record changes.

---
## CAND2 — Memory-vs-compute bound classification (R_agg)

*Status: implemented, verdicts INVALIDATED by review, amendment v1.1
signed off (2026-12-27). Pass A: builder (eba48d6) — parser, gates,
floors, provenance, regression-identity verified sound. Pass B review
(glm-5.4) rejected the analysis path with quantitative findings:
(C1) device brackets include queue-behind-previous-job time (3-job
cycle, 40 µs staggered submissions, corr +0.63) → Σ brackets/token
double-counts execution 1.62×; (C2) ~3 jobs/token vs ~180 GEMMs/token
means per-layer matching is structurally void and the greedy matcher
force-matches (smoke H3 R̄ 377 was an artifact); (C3) the tok/s gate
made H3 unreachable whenever armed (spec logic conflict).
Preliminary corrected number (W1, placeholder metadata, disclosed):
per-token aggregate R_agg ≈ 4.0 vs full-blob floor — H3 direction,
i.e. neither published floor explains decode time (effective BW
~12.6 GB/s vs 50 microbenchmarked). Amendment v1.1 (§Amendment)
implements the aggregate verdict; per-layer matching demoted behind a
structural gate. Backlog ref: docs/BACKLOG.md CAND-2. Evidence:
docs/LITERATURE-NOTES.md §[1]/§[2]/§[3]; HARVEST-DIFF §1.*

## Problem

CAND-1 showed (runs/npu-120s: submit p50 0.024 ms vs device p50
40.66 ms) that decode time is essentially all device-side. The device
side is a black box: the driver emits no per-job DMA/compute/firmware
signal (LITERATURE-NOTES §[7], unanimous across both extraction passes).
So the tool can say *how long* the NPU took but not *why* — and the
operator's working belief "the bottleneck is largely memory" is
anecdotal. This spec turns that belief into a measured, falsifiable
verdict.

The mechanism (literature-converged): a GEMM/GEMV layer's minimum time
is predictable from its shape, dtype, and the machine's bandwidth/throughput
constants. The larger of the DRAM floor and the compute floor binds.
Measured time ≈ floor → physics (memory- or compute-bound, per which
term). Measured ≫ floor → the stack is spending time the models don't
explain, and *that* residual becomes the new investigation target
(CAND-5 overhead intercept, E4 firmware bracket, mailbox gaps). Either
way the question "where is the time going" gets a bounded answer.

## Amendment v1.1 (2026-12-27, operator signed; supersedes §Analysis,
§Output contract verdict lines, and the tok/s gate direction)

1. **Primary verdict = per-token aggregate.** R_agg = T_token /
   Σ_floors(full declared layer set, with per-instance `count:`).
   T_token = correlated request device time / completion tokens
   (requires `--correlated` + SSE for any verdict; without a token
   count: bands + floors printed, verdict withheld with that named
   reason — do NOT force arming the gate with absent data).
   Pre-registered bands unchanged: H1 if ΣDRAM ≥ Σcompute and
   R_agg ∈ [1.0, 1.5]; H2 symmetric on compute; H3 if R_agg > 2.0;
   else mixed/unclassified partition reported honestly.
2. **De-queued bracket primitive.** Per-job execution time =
   end_i − max(sent_i, end_prev_same_lane). Its sum equals the lane
   union (verify in tests against busy_pct_by_lane). Clustering and
   any per-band detail operate on de-queued values only.
3. **Per-band detail demoted to secondary.** No cluster→layer matching
   unless a structural gate passes: jobs/token on the dominant decode
   lane ≥ modeled layers/token (Σ count). Otherwise print
   "bundled: N jobs/token < M layers/token — per-layer matching not
   applicable". The force-match behavior of the greedy matcher is
   removed: clusters may be unmatched (no layer identity claimed).
4. **Metadata `count:` key** (positive int, default 1) per layer;
   blob gate and Σ_floors use per-token totals = Σ over instances.
5. **Gate direction fixed (C3).** Withhold verdict ONLY when observed
   is FASTER than the floor (predicted/observed ratio > 2 → physically
   impossible → "metadata suspect"). Observed slower than floor is
   the H3 *measurement*, not a metadata error.
6. **Capture-aware residual path.** The H3 residual list is filtered
   by what this capture actually carries (sidecar present? mbox
   events? correlated window?), citing counts.
7. **Verdict labels.** "mixed" reports only classified arms; the
   unclassified time-share is reported separately as "unclassified",
   never as an arm.
8. **Validation includes the serialization reading:** the de-queued
   primitive's sum must equal lane-union time on the real 200tok
   capture (the C1 proof reproduced as a test), and the A/B/C 3-job
   cycle structure is reported (cycle length, stagger) when detected.
9. Nits fixed: --fixed-overhead-us validated (non-negative, floors
   > 0 guarded), clock units (Hz printed as Hz), single `note:`
   placement, unmatched-layer name list bounded, dead clock param
   removed or used, `withheld` flag consistency, old-trace + metadata
   combination tested.

Everything not listed above (metadata provenance, gates, floor
formulas/constants, output disclosure discipline, non-goals, DoD
items 1–3/5–7 adapted to the aggregate path) remains in force.

## Amendment v1.2 (2026-12-27, telemetry-first T_token)

Motivation: the stream-100tok anomaly and the gemma3-1b run both showed
span-based T_token over-reports decode time (idle keepalive tails,
prefill inclusion) — by 2.6 ms on a clean capture and 3x on a polluted
one. FLM's usage chunk (already parsed by correlate for completion
tokens) carries `decoding_duration`, the server-authoritative decode
time.

1. **correlate** passes the usage telemetry through to the correlated
   JSON per request: `decode_duration_s` (FLM `decoding_duration`),
   `prompt_tokens`, `completion_tokens` (existing), `prefill_duration_s`
   (`prefill_duration_ttft`). Absent usage chunk → keys absent (never
   zero-filled).
2. **report Bound T_token priority**: (a) correlated
   `Σ decode_duration_s / Σ completion_tokens` when telemetry present
   for every request (label `telemetry`); (b) else de-queued device
   time / completion tokens (label `span-dequeued`); (c) else span
   duration / tokens (label `span-raw`, prior behavior). The label is
   disclosed in text and JSON — consumers must see which T_token they
   got.
3. Fallback hierarchy is per-capture, not per-request: any request
   missing telemetry downgrades the whole capture to (b) with a note.
4. All bands/thresholds unchanged; this changes the numerator source
   only.

## Hypotheses and pre-registered decision rule

Thresholds committed BEFORE any capture. They are generous to H1 on
purpose: model constants carry ±20–30% honest uncertainty (BW basis,
clock variance, quantized byte-widths). Moving a threshold after seeing
data is motivated reasoning and is out of bounds.

- **H1 (primary) — decode is DRAM-bandwidth-bound.** The time-weighted
  majority (>50%) of matched cluster time has R = cluster median /
  DRAM floor ∈ [1.0, 1.5], and the DRAM floor ≥ compute floor for
  those clusters.
- **H2 (alternative) — compute-bound.** Dominant clusters match the
  compute floor within the same band, with compute ≥ DRAM.
- **H3 (refutation arm) — neither floor explains the time.** Matched
  clusters uniformly R > 2 against BOTH floors. "Largely memory" is
  then retired, and the spec's §Residual-path section governs.
- **Mixed** — clusters split across arms (the likely honest outcome for
  a real multi-layer model: e.g. lm_head/embedding memory-bound, small
  matmuls overhead-dominated). Reported as a partition, never collapsed
  into one verdict.

## Inputs (operator-supplied metadata, provenance first)

A per-model metadata file, supplied per capture via `report
--model-meta FILE`:

```yaml
# gemma3-1b-flm.meta.yaml — hand-authored from the gemma3-1b
# architecture (HF config of the same name/shape); quantization is
# FLM-internal, byte widths below are DECLARED and gated (see gates).
model: gemma3-1b-FLM
clock_basis_hz: null        # optional override; else sidecar clocks used
dram_bw_gbps: null          # optional override; else 50 (LITERATURE [2] §5.2.1)
layers:
  - {name: "tok_emb+lm_head", m: 1, n: 262144, k: 1152, dtype_bytes: 4.0, class: gemv}
  - {name: "attn.qkv",  m: 1, n: 2048, k: 1152, dtype_bytes: 0.5, class: gemv}
  - {name: "attn.o",    m: 1, n: 1152, k: 2048, dtype_bytes: 0.5, class: gemv}
  - {name: "mlp.up",    m: 1, n: 4096, k: 1152, dtype_bytes: 0.5, class: gemv}
  # ... every GEMM/GEMV class expected per token; class: gemm|gemv|other
```

Rules:

- **v1 is an explicit operator file** — no HF/GGUF auto-parsing (future
  convenience layer). Provenance: the file is copied verbatim into the
  JSON output (`split`-style sibling, `bound.model_meta`), so every
  claim traceably names its declared inputs.
- **Sanity gates (hard, refuse-with-actionable-error):**
  1. `Σ(layer bytes) ≈ model blob size` within [0.5×, 1.5×] — catches
     wrong/missing layers and wildly wrong dtype widths. Model blob size
     comes from the operator on the command line (`--model-blob-bytes`)
     or the metadata file.
  2. Shapes positive integers; dtype_bytes > 0; at least one layer;
     `class` in the allowed set. Malformed input → one-line actionable
     error (repo convention).
- **Decode flops count bytes moved ≈ weights once per token** (weights
  not cacheable: L2 is 4 MB vs model ≥ 0.5 GB — disclosed assumption,
  LITERATURE [2]/[6]).
- Activation/K/V byte terms are second-order at m=1 vs weight reads;
  v1 computes the weights-read floor and DISCLOSES that activations are
  not modeled (the floor is therefore optimistic — R is biased down,
  i.e. generous to H1; consistent with the threshold philosophy).

### Floors (one definition each, module constants cited to equations)

- **DRAM floor (ms)** = layer_bytes / (BW_gbps × 1e9 / 1e3), where
  layer_bytes = m·n·k·dtype_bytes (weights for the m=1 token; m>1
  handled by the same formula with the activation term disclosed as
  omitted).
- **Compute floor (ms)** = 2·m·n·k / (TOPS_achievable × 1e12 / 1e3),
  TOPS_achievable = min(TOPS_peak_basis, best-measured-ARRAY TOPS from
  [2] Tables 2–3 for the dtype, disclosed). Both floors computed for
  every layer; the binding term is max of the two (plus disclosed
  "~3 µs/tile-class fixed overhead" optional additive term from [9] §4,
  off by default, flag-controlled).

## Analysis (duration clusters ↔ layers)

1. Cluster the device-bracket (sent→fence) durations of the decode
   span: 1-D gaps with a minimum-separation rule (default: gap ≥ 25%
   of the running range; single knob, disclosed). Clusters are
   fingerprints only — no claim that a cluster IS a layer.
2. Compute R = cluster_median / floor for every (cluster, layer) pair;
   match greedily on |log R| with the constraint that a layer matches
   at most one cluster. Matched pairs feed the verdict; unmatched
   clusters and unmatched layers are reported as such (the model is
   silent about them — disclosed, never forced).
3. Verdict per §Decision rule over the matched, time-weighted set.
4. tok/s cross-anchor: Σ floors over the per-token layer set →
   predicted tok/s; reported next to SSE-observed tok/s. If they
   disagree by >2×, output states "metadata suspect — bound claims
   withheld" (the bad-metadata failure mode, gated not guessed).

## Output contract

Text (new `Bound` section after the split block; JSON sibling
`summary["bound"]`):

```
Bound (gemma3-1b-FLM, meta supplied: gemma3-1b-flm.meta.yaml):
  clusters: 4 (matched 4; unmatched 0)
  band 41.2 ms  ≈ mlp.up   R_mem 1.28  R_comp 0.09  → DRAM-bound
  band 56.1 ms  ≈ mlp.gate R_mem 1.31  R_comp 0.11  → DRAM-bound
  band 12.3 ms  ≈ attn.qkv R_mem 1.44  R_comp 0.31  → DRAM-bound
  band  0.9 ms  unmatched  (below all floors; likely small ops/overhead)
  verdict: H1 (DRAM-bound) — 87% of matched token time, R̄ 1.34
  tok/s: predicted 31.2 vs observed 28.4 (ratio 0.91; within gate)
  assumptions: BW 50 GB/s [2] §5.2.1; clocks from sidecar (p50 1267 MHz);
  weights-read floor only, activations omitted (R biased down);
  thresholds pre-registered 1.5/2.0 (CAND2-SPEC §Decision rule)
```

No metadata → `Bound: no model metadata supplied — bound classification
unavailable (--model-meta FILE)`; note only, exit unchanged. Bad gates →
refusal with the failing gate named. All disclosure discipline rules
(never invent, single constant definitions, provenance verbatim) apply
as in FRAME-SPEC/CAND1-SPEC.

## Residual path (H3 — where else the time can be)

If H3 fires, the spec does NOT conclude "the model is wrong"; it names
the remaining suspects in order, each with its existing measurement
instrument: firmware execution inside ERT (E4 firmware bracket),
per-job fixed overhead (CAND-5 intercept), mailbox IPC queueing
(mbox tail/head depth), clock throttling (power sidecar), and driver
scheduling gaps (debug_point run gaps). The output lists which
instruments have data in this capture and which investigation they
support. H3 is a redirect, not a dead end.

## Non-goals

- No per-job layer identity (statistical cluster matching only).
- No auto-extraction of shapes from HF/GGUF/FLM blobs (v2 convenience;
  the sanity gate above is what makes hand-authored metadata safe).
- No attention/prefill-flop modeling beyond the m·n·k GEMM/GEMV class;
  softmax/normalization are "other" and live in unmatched/unmodeled.
- No new capture requirements; post-processing over existing artifacts.

## Acceptance (DoD)

1. Fixture-based: a synthetic fixture with known bands → clusters,
   R values, verdict, and tok/s gate all hand-checkable and pinned in
   tests (recorded in FIXTURE-NOTES.md like CAND-1 anchors).
2. Gates tested: each sanity-gate failure refuses with its named error;
   tok/s gate >2× discrepancy withholds verdict.
3. Disclosure completeness test: JSON contains verbatim model_meta,
   all constants with sources, thresholds, and the assumption lines
   (grep-able single constants; no duplicated definition strings).
4. Absent-metadata and old-trace paths: note only, exit unchanged.
5. Clusterer is a pure function (module `bounds.py`, stdlib only,
   no I/O), unit-tested on synthetic distributions incl. the observed
   trimodal fixture shape.
6. Verdict logic tested for all four arms (H1/H2/H3/mixed) on synthetic
   R sets — the decision rule is table-driven, one constant per arm.
7. README documents `--model-meta` + the Bound section; docs-
   conformance passes.
8. Full suite green; no changes to record/correlate/E4/frames.
