# Research mandate and requirements

## Mandate (2026-12-27, operator-directed)

xdna-trace exists to make the AMD XDNA2 NPU usable and *verifiable*
for practitioners on Linux — people running LLM workloads through
open stacks (FLM, llama.cpp backends, ONNX-Runtime paths) who today
cannot answer basic questions: is my workload running well? why not?
compared to what? Broader (VISION.md, ecosystem vantage, 2026-12-27):
research serves ECOSYSTEM opportunity-finding — product/market
awareness of the NPU-PC wave, not only tool gaps — and contributions
may land anywhere in the ecosystem (upstream, runtimes, docs,
knowledge), not necessarily in xdna-trace. A finding is in scope
when it identifies one of four gap classes:

1. **Ecosystem gaps** — who is blocked from effective use of the
   silicon, and by what missing tooling/knowledge (the primary
   class; e.g. open backends at 0.6% utilisation with no instrument
   to locate the problem).
2. **Knowledge gaps** — claims the ecosystem relies on that nobody
   has measured for this hardware (e.g. effective DRAM bandwidth at
   our operating point).
3. **Instrument gaps** — what cannot be measured from Linux userspace
   that practitioners need measured (our home turf; never assumed
   to be the only class).
4. **Credibility gaps** — published claims that outrun their
   evidence, where our measurements can confirm or refute.

Optimization target (2026-12-29, operator): prioritize findings that
localize a performance/efficiency loss in an existing FOSS stack to a
mechanism and a testable code/kernel/config change, backed by
xdna-trace before/after evidence (VISION.md §Optimization bar).
Documentation cleanups and paper-artifact supplements are secondary;
unmeasured commentary is out.

Run discipline (empirically grounded this iteration): ONE source per
delegation for deep source/paper extraction. Bulk deep-reads produced
zero adopted findings; single-source runs produced all of them.
Reading is targeted — a read is commissioned by a named gap class and
candidate requirement, never for coverage. **Bounded exception (survey
passes):** multi-source market/friction surveys (developer-stack
friction maps, bounded app inventories) use the separate survey-pass
contract (~/.pi/agent/briefs/survey-pass.md) with a hard source budget
and no per-source ledger; they never deep-read papers in bulk.


Source of truth for feature derivation. Each requirement states the
problem from first principles, the fix, the benefit, and the audience.
Derived from the gap ledger (docs/GAPS.md — index and status only) and
the research archive (). A requirement becomes a spec
(docs/*-SPEC.md) when implementation is scheduled; it does not become
code directly from this file.

## R1 — Sidecar baseline-stability diagnostic

- **Problem:** NPU energy attribution depends on a quiescent power
  baseline; the only published energy papers on this SoC family either
  drift their baseline 51% across sessions (W2-15) or take a
  single-shot baseline with no drift check at all (W2-16). Our
  return-to-baseline integration is silently invalid if the baseline
  moves mid-capture — and today nothing would tell us.
- **Fix:** the power sidecar records a quiescent baseline window
  (pre/post capture); report publishes baseline start/end values and a
  drift percentage; energy figures are flagged when drift exceeds a
  disclosed threshold (pre-registered, e.g. 10%).
- **Benefit:** energy numbers (mJ/token) become auditable — a reader
  can see whether the baseline held without re-running anything.
- **Audience:** anyone citing our energy figures (RESULTS.md readers,
  FLM maintainers, energy-paper authors); us, before any external
  energy claim.

## R2 — Frame: DDR/memory frequency disclosure + peak-basis line

- **Problem:** the DRAM floor constant (50 GB/s) is an
  operating-point value, but captures disclose only NPU clock — DDR
  state is unrecorded, and peak bases differ across every published
  source (1.65 vs 1.8 GHz; [2] vs [9]). Two captures of the same
  workload can differ 3× for reasons the frame cannot currently
  explain.
- **Fix:** frame records DDR/memory frequency alongside NPU clock
  (or an explicit "not exposed by platform" marker — the driver
  sensor ioctl may not expose it; the honest fallback is disclosure
  of absence), plus a peak-basis line stating cores × MACs/cycle ×
  clock with the captured clock percentile, so any %-of-peak claim by
  a reader is reconstructable.
- **Benefit:** cross-run and cross-paper comparisons become
  well-defined; the "at the wall" claim becomes conditional on a
  recorded operating point instead of an implicit one.
- **Audience:** maintainers reading attached traces; anyone comparing
  our numbers to published ones (the cross-paper basis mismatch is
  documented in the research archive).

## R3 — Two-stack measurement campaign (external contribution)

- **Problem:** the ecosystem cannot currently distinguish "silicon
  limit" from "tooling inefficiency" on XDNA2: the FLM runtime
  decodes at the DRAM weight-streaming wall (our result), while the
  open llama.cpp XDNA2 backend reports 0.6% AIE utilisation
  (W2-18) — but no instrument existed to measure both and separate
  the explanations.
- **Fix:** run xdna-trace captures against the open backend's decode
  path (llama.cpp/OLLAMAAMDNPU on Ryzen AI MAX 385 or our host),
  produce per-stack bound classifications, and publish the comparison
  (upstream issue/discussion with traces attached).
- **Benefit:** converts an anecdotal performance gap into a measured,
  located one; gives the open backend a concrete optimization target;
  demonstrates the tool on a second runtime (the strongest possible
  validation that xdna-trace is runtime-agnostic).
- **Audience:** llama.cpp XDNA2 backend developers, FLM, anyone
  choosing a runtime.

## R4 — DDR-frequency sweep (floor-basis measurement)

- **Problem:** the 50 GB/s DRAM constant is borrowed from one paper's
  microbenchmark ([2]); the literature contains no DDR-frequency sweep
  for this platform (EnerInfer scales NPU and DDR jointly and cannot
  separate bandwidth from power). Our R_agg verdicts inherit that
  unverified constant.
- **Fix:** a controlled sweep (if the platform exposes DDR frequency
  control — capability probe first; on Windows-tooling platforms this
  may be infeasible on Linux, in which case the requirement converts
  to "measure effective BW directly" via a streaming microbenchmark
  at fixed NPU clock) producing effective-BW-vs-frequency data;
  CAND-2 floors then cite the measured curve.
- **Benefit:** the floor stops being borrowed; R_agg becomes
  self-contained; the sweep data is itself novel for client XDNA2.
- **Audience:** us (self-contained verdicts); the research corpus
  (fills the gap [17] exposed).

## R5 — FW_BUF_TRACE capability probe (firmware-trace instrument)

- **Problem:** a job's interior (DMA vs compute vs firmware) is
  invisible to userspace tracing; E4 can only bracket it
  statistically. The mainline UAPI now defines FW_BUF_TRACE/FW_BUF_LOG
  (R22 in the citation list), so a firmware-side trace channel may
  exist on this hardware.
- **Fix:** capability probe (doctor-style: attempt HWCTX CONFIG with
  ASSIGN_FW_BUF type TRACE on the host kernel 7.3.9, whose GET_ARRAY
  path is confirmed live in kallsyms); if attach succeeds,
  reverse-engineer the payload format (firmware-defined, undocumented)
  and evaluate whether per-phase trace packets answer the E4 residual
  questions.
- **Benefit:** if the payload carries phase markers, the
  DMA-vs-compute-vs-firmware split — currently model-only — becomes
  measurable. Highest-upside instrument on the board.
- **Audience:** us; upstream amdxdna (the ABI is new and its payload
  is undocumented — our findings would be new upstream knowledge).

## Non-requirements (recorded decisions)

- Per-operator energy attribution: requires isolation benchmarks
  (M); out of userspace-trace scope by design — documented boundary,
  not an oversight.
- CAND-4 (QUERY_HW_CONTEXTS probing): parked — shared-host problem
  this machine doesn't have.
- SEP-1 (hardware trace-unit lane): parked — requires recompiling
  workloads; revisit only when a claim needs in-job cycle accuracy.
