# Should this workload run on the NPU?

The measured routing table for this instrument. Chat workloads
route as the summarization (decode-bound) class. Source of truth is
[benchmarks/RESULTS.md](../benchmarks/RESULTS.md). Every number here
is copied verbatim from it, not re-derived. If this file and
RESULTS.md ever disagree, RESULTS.md wins and this file is regenerated.

as of the prefill-ramp amendment: numbers copied verbatim from
RESULTS.md, whose sha256 at authoring time is `9d7992f4d33c599faaef35d29ac9e2c706d4a444aa8ecff450b06fe506df8bb3`.
Verify: sha256sum benchmarks/RESULTS.md — matching hash means this
file's source content is unchanged; mismatch means RESULTS.md moved
and this document must be regenerated before trusting it.

## Scope (read before trusting anything below)

**This table is one host (Ryzen AI 7 350), one model per workload
class, three trials per cell, and the NPU plane is not
like-for-like with the CPU/iGPU plane.** Measured session-to-session
drift (26.0 vs 33.6 J/doc on the embeddings CPU cell) is larger
than several margins below. The decode-bound NPU result (8.0x) is
robust to all of this; treat the embeddings ordering as
direction-only. Details in every section that follows.

- One host (Ryzen AI 7 350), one model per workload class, n=3 trials
  per cell, AC power, ambient 25 C. These are single-host/single-model
  measurements, not fleet-wide laws.
- **Plane asymmetry.** CPU and iGPU share the same measurement plane
  (RAPL package-0, includes SoC/RAM). The NPU row is the amdxdna
  driver plane, which excludes CPU orchestration. The comparison is
  asymmetric, and the *true* system ratio lies **between the (a)
  request-level and (b) frozen-boundary numbers**. This caveat travels
  at full weight with every NPU figure below.
- FLM serializes concurrent requests on both workload classes
  (measured, pre-registered verdict). **No batch correction belongs
  in fleet formulas**.
- Measurement context (trace overhead, power overlay validation) is in
  [RESULTS.md](../benchmarks/RESULTS.md); the corpus and how to
  reproduce each column is in
  [benchmarks/REPRO-CPU.md](../benchmarks/REPRO-CPU.md)
  (§ [Corpus table](../benchmarks/REPRO-CPU.md#corpus-table-which-corpus-belongs-to-which-column)).

## Summarization (decode-bound; 10 transcripts, gemma3-1b)

| backend | J/task | mJ/tok | wall/task | plane |
|---|---|---|---|---|
| CPU (llama.cpp) | **61.1** (60.8–73.8) | 581 | 4.8 s | RAPL package-0 |
| iGPU (Vulkan, Radeon 860M) | 95.3 (88.9–95.8) | 892 | 4.54 s | RAPL package-0 (shared with CPU) |
| NPU (FLM) | **7.61** at frozen boundary (b); 4.99 request-level (a) | 74.5 (b) / 48.9 (a) | 2.9 s | amdxdna driver ⚠ asymmetric |

- **Winner: NPU (FLM).**
- Margin: NPU is **8.0× less energy than CPU and 12.5× less than
  iGPU** at the frozen boundary, ~1.7× faster per task.
- Measurement plane: CPU/iGPU = RAPL package-0 (shared); NPU =
  amdxdna driver ⚠ asymmetric; the true system ratio lies between the
  (a) and (b) ratios.
- Confidence: n=3 trials per cell, medians ± IQR over valid runs;
  reproduced twice independently by fresh eyes (see ledger below).
- Caveats: single host, single model. Within the shared package-0
  plane the iGPU costs ~56% MORE energy than plain CPU for ~5% less
  wall time. Routing decode-bound work to the iGPU buys nothing.

## Embeddings / indexing (prefill-bound; 10 transcripts, batch 1)

| backend | J/doc | docs/s | plane |
|---|---|---|---|
| CPU (llama.cpp) | 33.6 (33.2–34.1) | 1.10 | RAPL package-0 |
| iGPU (Vulkan, Radeon 860M) | **12.7** (12.3–15.2) | 3.23 | RAPL package-0 (shared with CPU) |
| NPU (FLM) | 0.655 (0.653–0.659) ⚠ **equivalence gate FAIL** | 1.04 | amdxdna driver ⚠ asymmetric, not equivalence-gated |

- **Winner: iGPU (Vulkan)**.
- Margin: 2.6× less energy per doc than CPU (12.7 vs 33.6 J/doc) and
  ~3× faster (3.23 vs 1.10 docs/s).
- Measurement plane: CPU/iGPU = RAPL package-0 (shared); NPU =
  amdxdna driver ⚠ asymmetric.
- Confidence: n=3 per cell. iGPU-vs-CPU cosine equivalence PASSED
  (0.99955). **The NPU embeddings cross-quant equivalence gate
  FAILED** (mean cosine 0.9746 < 0.99 pre-registered gate); the NPU
  figure is direction-credible, magnitude-INCOMMENSURABLE (FLM quant
  undisclosed), and must not enter the fleet formula as-is. The NPU
  is cheaper still on paper, but only if that caveat is acceptable for
  the use case.
- Caveats: FLM serialization CONFIRMED on this class too (batch-1 →
  batch-8 buys only +34% docs/s on NPU; CPU/iGPU flat by pin).

## Routing verdict

**Short prompts:** prefill efficiency ramps with prompt length on
the summarization model: 202-207 tok/s at 109 prompt tokens,
367-377 at 259, 667 at 609 (last cell n=1). Short-segment
workloads (ASR segments, sentence translation) sit at the bottom
of that ramp and pay a 2-3x per-token prefill penalty relative to
~600-token prompts on this host; interactive chat with short
prompts pays it per request. See RESULTS.md "Prefill prompt-length
ramp" for the numbers and the open-cause caveat.

Copied verbatim from RESULTS.md's matrix section.
Decode-heavy chat workloads route as the summarization
(decode-bound) class; see that row.

- **Summarization (decode-bound): NPU.** 8.0× less energy than CPU,
  12.5× less than iGPU, ~1.7× faster. iGPU saves nothing over plain
  CPU on energy and is a slight penalty.
- **Embeddings/indexing (prefill-bound): iGPU first.** 2.6× less
  energy than CPU, ~3× faster. It is the only workload where the iGPU
  pays. NPU is cheaper still, but only if the equivalence caveat
  (cosine FAIL cross-quant) is accepted for the use case.
- **Generalizing (one host, one model per class):**
  on this APU, decode-bound LLM inference gains nothing from the iGPU
  (shared DDR5: no bandwidth advantage over the CPU cores);
  compute-bound prefill does. Planes are asymmetric for the NPU
  column.

## Fleet math (frozen boundary; parametric, labeled placeholders)

Copied verbatim from RESULTS.md's matrix section. These figures are
**parametric and labeled as such**. They are placeholder assumptions, not
measurements:

- Summarization: ~(61.1 − 7.6) J × 100 tasks/day ≈ **5.4 kJ/day/seat**
  (frozen boundary, per the fleet formula in the campaign evidence
  pack).
- Embeddings per 1k docs: CPU **33.6 kJ**; iGPU 12.7 kJ; NPU ~0.65 kJ
  IF the equivalence caveat is accepted: direction-credible,
  magnitude-incommensurable (FLM quant undisclosed); say exactly
  that, do not put the NPU figure in a fleet formula.

## Reproducibility ledger — both outcomes recorded

Copied verbatim from RESULTS.md's matrix section; both outcomes travel
with the table:

- **WO-1 iGPU cell: reproduced twice independently — PASS.**
  Single-trial fresh-eyes runs measured 95.3 J and 98.0 J per batch
  against the recorded 95.3 J median; pre-stated pass window
  [80, 105] J → both runs inside (95.3 exact, 98.0 near the top).
  Identical greedy token streams across reproductions.
- **WO-3 embeddings CPU cell: reproduced at −23%: PASS-window FAIL,
  recorded as such.** Fresh-eyes rerun: median 26.0 J/doc
  (26073/25997/25682 mJ/doc, tight IQR) vs the recorded 33.6 J/doc
  (−22.7%), wall 7.5 s vs ~9.1 s (~18% faster), dims PASS. Not
  contamination: timestamps separate the sessions cleanly. The
  cause is a systematic cross-session machine-state difference;
  attribution is open. Named candidates: frequency/thermal state.
  The repro captured one MHz/governor snapshot at session start,
  not per trial (now closed: the harness ships per-trial state).
  The matrix keeps the original recorded medians; both numbers
  stay recorded per the freeze discipline.
- **WO-2 erratum (2026-12-13, Amendment v0.10.0 contrast run).**
  Pre-registered governor-pinned contrast, same session discipline
  (3 measured trials per condition, warmup discarded, per-trial
  `state` records shipped by the harness):
  - as-found (powersave): median 25.4 J/doc
    (25089/27650/25351 mJ/doc)
  - governor-pinned (performance): median 25.7 J/doc
    (25672/26735/25749 mJ/doc)
  - delta: 1.6% median, below the pre-stated 10% threshold; wall
    identical (7.4–7.5 s/doc)
  - per the committed outcome→conclusion map: the governor-state
    hypothesis is UNSUPPORTED; attribution stays OPEN. Governor
    pin is ruled out as sole cause; thermal and other machine
    state remain the named untested candidates.
  - the as-found condition of this run landed at ~25 J/doc,
    matching the fresh-eyes session (26.0 J/doc) rather than the
    original 33.6 J/doc. The cross-session state difference is
    real and persists today; it is not the governor.
  - raw artifacts: `benchmarks/runs/state-contrast-20261213/`
    (gitignored)

## Pointers

- Full result narratives and honest caveats per section:
  [benchmarks/RESULTS.md](../benchmarks/RESULTS.md)
- How to reproduce a column, and which corpus belongs to which
  column: [benchmarks/REPRO-CPU.md](../benchmarks/REPRO-CPU.md)
  (§ [Corpus table](../benchmarks/REPRO-CPU.md#corpus-table-which-corpus-belongs-to-which-column))
- Why this instrument exists: [docs/POSITIONING.md](POSITIONING.md)
