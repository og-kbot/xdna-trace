# Candidate backlog — xdna-trace ecosystem harvest

Continuity file: every feature idea or separate-contribution idea surfaced
by the literature harvest lives here with its verdict, until it becomes a
spec or is rejected. Chat sessions are not artifacts; this file is. Each
candidate cites its evidence in docs/LITERATURE-NOTES.md (section refs).
Nothing here is committed work — a candidate only moves to "spec'd" when
it has its own spec file in docs/ and the operator signed off.

Harvest status: 6 of 14 references read ([9][6][7][8][1][2]); remaining
[3][4][5][10][11][12][13][14] delegated.

Framing (operator, 2026-12-27): xdna-trace is the framing device for the
broader XDNA2 ecosystem research, not the only destination. Candidates may
target xdna-trace, the benchmarks/docs, upstream (amdxdna, Lemonade), or
standalone experiments — the host's NPU (Ryzen AI 7 350) is available for
testing. Every candidate names its use case; a candidate without one is
vetoed on sight (session precedent: the frame-spec detour).

## xdna-trace candidates

### CAND-1 — Driver-queue vs device-time split
- Source: LITERATURE-NOTES §[7] (tracepoint inventory; `sent to device`
  phase, already captured by parse.py, unused by report).
- Use case: blame a slow token to host submission (run→sent) vs
  device/firmware (sent→fence); RESULTS.md workflow step 2.
- Cost: report arithmetic only; no new capture.
- Verdict: SPEC-NOW (operator green-light pending since 2026-12-27).

### CAND-2 — Operator-metadata roofline bounds (memory-bound vs compute-bound)
- Source: LITERATURE-NOTES §[1] (analytical model inputs, Eqs. 3–10) +
  §[2] (system model Eqs. 6–10, DRAM BW ≈50 GB/s XDNA2, ARI sweep).
- Use case: THE memory question — classify jobs/request spans as
  memory-bound vs compute-bound when the operator supplies layer dims +
  dtype; decode-is-memory-bound is currently a labeled hypothesis ([2]
  leaves GEMV to future work); this measures it.
- Cost: new optional metadata input + disclosed bounds computation;
  model omissions (firmware, DRAM latency, NoC) must be stated.
- Verdict: SPEC-NEXT (directly serves the bottleneck question).

### CAND-3 — Peak-basis disclosure in frame (amendment to FRAME-SPEC)
- Source: LITERATURE-NOTES §[1] Table 1/2 + §[2] peak bases (1.0/1.8 GHz;
  note [1] used 1.65 GHz — bases disagree between papers, which is itself
  the argument for disclosing ours).
- Use case: publish cores × MMAC/cycle × clock formula + basis next to our
  clock p50 so anyone can compute peaks from our occupancy numbers.
  Disclosure, not a FLOPs claim; rides along with any next frame change.
- Verdict: CHEAP-ADD to the next frame-touching change.

### CAND-4 — QUERY_HW_CONTEXTS / QUERY_AIE_LOAD probing in record
- Source: LITERATURE-NOTES §[8] (per-hwctx migrations/preemptions/errors;
  load_percent snapshot).
- Use case: lane interference on shared machines; driver-side busy%
  cross-check.
- Verdict: PARKED — new privileged ioctl surface for a problem this host
  doesn't have (single workload). Fires if we ever trace multi-tenant.

## Separate contributions (not xdna-trace features)

### SEP-1 — Re-instrumented hardware-trace validation lane
- Source: LITERATURE-NOTES §[2] (trace unit = compile-time IRON
  instrumentation → ShimTile DMA → XRT host BO; cannot attach to
  production workloads).
- Use case: calibrate how much of a production job's sent→fence span is
  DMA vs compute on MATCHING shapes (build controlled GEMM designs with
  enable_trace, compare against xdna-trace spans of the same shapes).
  Reframes FURTHER_READING's "second capture lane" — not attachable to
  Lemonade/FLM; that erratum is recorded.
- Verdict: PARKED — heavy; only when calibration blocks a claim.

### SEP-2 — Decode memory-bound measurement (GEMV gap)
- Source: LITERATURE-NOTES §[2] (GEMV explicitly future work; decode
  M≈1 mapping labeled hypothesis).
- Use case: the ecosystem claim "decode is memory-bound on XDNA2" is
  currently unmeasured in the literature; CAND-2 metadata + our captures
  could produce the first measurement — candidate standalone writeup or
  bench-markdown contribution to [2]'s authors / MLIR-AIE community.
- Verdict: OPEN — depends on CAND-2 existing first.

## Rejected / vetoed
(none yet)

## Decision log
- 2026-12-27: frame disclosure shipped (commits e26d648, 71c4ea4,
  15b9f87); spec peak-refusal rationale corrected from "grid not public"
  to "trace carries no FLOPs" after primary-source read of [9]
  (commit 93b211f). Operator rule adopted: agent selection is the
  operator's call; primary source before digest; candidate without use
  case is vetoed.
