# Benchmark Protocol — five-number matrix (harness v2)

Status: ACTIVE SPEC. This file is authority: run the protocol as
written or amend it first (through PR). Results go to RESULTS.md as
they land; honest negatives are findings, not failures.

## Purpose

Attach five numbers to each workload cell of the matrix, with noise
bars, under the energy-accounting rules below. This is the protocol
the future `xdna-trace bench` (if ever promoted) must transcribe.

## The five numbers (per cell, per model)

1. **Prefill latency (TTFT)** — ms, from lemond's journal line
   `(Telemetry) Inference completed: ... ttft=<s>` (emitted ONLY when
   the request payload sets `"stream_options": {"include_usage":
   true}`; streaming requests, see README's record example)
2. **Decode throughput** — tok/s, server `tps=` from the same
   telemetry line; trace-side tok/s (completion_tokens ÷ decode-span
   wall from correlate) recorded alongside. The two disagree BY
   DESIGN (server counts prefill+decode wall; the trace span is
   decode-only) — both are reported, never averaged
3. **Inter-token latency p50** — ms, from correlate's per-request
   job-bar nearest-rank p50
4. **Energy per token (derived)** — mJ/tok, request-level
   ∫power over the request fence-pair window ÷ completion_tokens
5. **NPU power during decode** — median mW over the request window

Every number is the **median over N=3 runs**; **IQR is the noise bar**
and is always printed. A number without its IQR is not a result.

## Environment header (mandatory in every RESULTS.md entry)

Host model, kernel release, amdxdna version (in-tree), FLM/Lemonade
version, NPU device id, date, AC/battery state, ambient idle power
(30 s baseline immediately before each cell). A results table without
this header is invalid.

## Matrix

Models: gemma3-1b-FLM, qwen3-it-4b-FLM.
Workload classes (per model):

- **short-decode**: ~30-token prompt, 128 max_tokens
- **long-decode**: ~30-token prompt, 512 max_tokens
- **prefill-heavy**: ~400-token prompt, 64 max_tokens

2 models × 3 classes = 6 cells × 3 runs = 18 captures. The batch
dimension is NOT in this matrix — it belongs to the busy% gate (D8).

## Energy accounting (the D4 decision)

- **Integration window: request-level only** (fence-pair span).
  Job-level energy requires adaptive sampling and is ticketed, not
  attempted (decision pre-committed; see DESIGN-draft.md).
- **Boundary experiment, built into the first run of each cell:**
  capture starts ≥30 s before the request and runs ≥60 s after; both
  boundary definitions are computed and BOTH are reported:
  (a) last-token boundary: ∫power over [request_start, request_end]
  (b) return-to-baseline: ∫power over [request_start, t_baseline]
      where t_baseline = first sample ≤ threshold for ≥5 s (20
      samples at the 250 ms grid), threshold = max(idle_median*1.1,
      idle_median + noise_floor), noise_floor = baseline IQR width
      floored at 20 mW — defends against gated devices: QUERY_SENSORS
      idle can read 0 mW on 17f0 (fresh-eyes F6), where idle*1.1
      degenerates.
  The difference (a vs b) IS the decay-tail datum.
  **FROZEN (2026-12-10, matrix pass 1, applying the pre-stated
  rule): headline boundary = (b) return-to-baseline.** Per-cell
  medians of (b)-(a): gemma3 +12.5/+64.1/+137.4%, qwen3
  +25.1/+26.9/+44.3% — >=5% in every cell (threshold 5%). Both
  numbers stay in RESULTS.md permanently; every headline energy
  figure names its boundary.
  **Batch semantics of (b)** (amended 2026-12-12, fresh-eyes F5):
  for a sequential batch, per-request tails run into the next
  request, so (b) is defined PER BATCH: one baseline -> end-of-batch
  tail window, energy divided by N requests. Single-request captures
  (or gaps >= the measured decay time) are the alternative when
  per-request tails are required. Fresh-eyes F5: gemma3 end-of-batch
  tail = +61% over request-level on the demo workload.

  **Freeze rule (pre-stated, before pass 1 runs):** compare the
  per-cell MEDIANS of (b)−(a) against (a). If (b)−(a) is <5% of (a)
  in every cell, freeze on (a) last-token — the decay tail is noise
  and the simpler boundary wins. If (b)−(a) is ≥5% of (a) in ANY
  cell, freeze on (b) return-to-baseline — the tail is real energy
  the workload caused, and omitting it understates cost. Using
  medians keeps a single noisy run from tipping the freeze; the 5%
  threshold is safely above this instrument's noise floor (idle IQR
  ~0.4%, spike data). Either way, both numbers stay in RESULTS.md
  permanently, and this rule is written before the data exists —
  the amendment applies the rule, it does not relitigate it.
- Sidecar absent / window <2 samples → figure omitted (existing
  behavior; never interpolated).

## Busy% gate (separate spike, own criteria, D3 of the design review)

Batched decode (batch ≥ 4 concurrent requests, short-decode shape):
PASS requires (i) peak column utilization > 0% on ≥2 consecutive
samples, (ii) utilization scales monotonically with batch size
{1, 4, 8}. Any other outcome is an honest negative and busy% stays
out of the overlay. Power/clock claims from the validated spike are
unaffected either way.

## Protocol hygiene (non-negotiable)

- Criteria pre-stated before running (F7). This file is the pre-statement.
- No cherry-picking: all runs are recorded, failed runs included with
  cause. A cell with 1/3 good runs is reported as 1/3, not as a median.
- Server state pinned: one FLM process, models pre-loaded, no other
  GPU/NPU load (doctor's idle-adjacent check is advisory here since
  it was dropped from v1 — state it in the header instead).
- Artifacts: sidecars retained per cell; trace .dat may be discarded
  after correlate output is archived (json + sidecar + correlated
  output are the record).
- The harness (benchmarks/bench_matrix.py) calls record.main and
  correlate.main — the same entry points a user's shell hits. It must
  not import record's private helpers; if it needs one, the package
  grows a public seam instead (DESIGN-draft.md).

## Promotion criteria for `xdna-trace bench` (decision recorded)

Promote only when (a) this protocol AND the energy boundary are
frozen across ≥2 workload classes in RESULTS.md, or (b) an external
user asks for it, or (c) the matrix exceeds ~3 workloads and
script-invocation friction is observed. Until then: script.
