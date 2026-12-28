# CAND-2 spec — metadata-driven bound classification (the memory question)

*Status: draft — operator sign-off pending (2026-12-27). Backlog ref:
docs/BACKLOG.md CAND-2 (SPEC-NEXT). Evidence: docs/LITERATURE-NOTES.md
§[1] (analytical inequalities, Tables 1–2), §[2] (system model Eqs. 6–10,
DRAM BW ≈50 GB/s measured on the SAME SoC class, Ryzen AI 7 350),
§[3] (three-level ridge points); HARVEST-DIFF §1 (independent convergence
of both extraction passes on this feature); duration-cluster fact from
runs/npu-clean-200tok-20261219 (trimodal bands 0–5/10–15/40–60 ms,
599 complete jobs). Envelope numbers in §Motivation are labeled
back-of-envelope and are NOT tool output.*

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
