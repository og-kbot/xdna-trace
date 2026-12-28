# CAND-2 spec — metadata-driven bound classification (the memory question)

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
