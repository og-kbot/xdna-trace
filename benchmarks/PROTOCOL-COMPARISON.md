# PROTOCOL-COMPARISON: CPU-vs-NPU baseline (v0.8.0) — DRAFT

Status: DRAFT for review. Spec-first; no CPU measurement until this
is approved. Extends benchmarks/PROTOCOL.md (which remains authority
for the NPU-side five numbers and the frozen energy boundary).

## Purpose

Fill the evidence pack's CPU term (E_cpu_per_task) so the fleet
formula stops being parametric. The decision it feeds: "route this
workload to NPU, save X J/day/seat." Stated precision target: **±10%**
is sufficient for that decision; ±1% is metrology theater and will
not be pursued.

## Feasibility spike results (2026-12-12, this host — measured, not assumed)

- **A CPU power counter EXISTS on 17f0**: the `intel_rapl` driver
  binds to AMD Zen (Fam 17h+ implements the RAPL MSR interface).
  Earlier assumption "no Intel RAPL on AMD" is FALSE for this host.
- `/sys/class/powercap/intel-rapl:0` = **package-0 domain WITH
  energy_uj** (the gate-1(c) spike used only the core sub-domain;
  package coverage was discovered by this feasibility spike).
  Granularity: 0.134 J per counter update at ~20 Hz; floor ≈ 2.7 W
  average over 5 s windows — adequate for kJ-scale tasks at ±10%.
- Package-0 covers cores + SoC. It does NOT include the NPU/AMF
  power plane. Implication (stated, not hidden): the CPU side's
  number includes its own orchestration overhead; the NPU side's
  driver-reported power excludes its orchestration. This asymmetry
  is inherent; the comparison must state which plane each side
  measures and not pretend they are commensurable.
- Non-monotonic multi-core readings at 5 s windows (2-core 31.8 W >
  4-core 24.7 W > 8-core 24.0 W) — boost transients and the ~25 W
  sustained PPT cap. Measurement windows must be ≥ task duration and
  repeated; the spec below requires ≥3 trials and median.
- Battery discharge: `power_now` reads 0 on AC (useless here) and
  discharge runs change machine state. REJECTED as primary method;
  optional cross-check only, on battery, clearly labeled.
- k10temp: temperature only, no energy. amdgpu hwmon exposes the
  iGPU plane (power1_average) — noted for completeness; not the CPU
  plane.

## Pre-registered comparison protocol (written before measurement)

1. **Counter**: package-0 energy_uj, sampled around the workload
   (bracketing reads, midpoint timestamps — same discipline as the
   NPU sidecar). Core sub-domain reported alongside for reference.
2. **Boundary**: SAME structure as the NPU freeze — per-batch
   return-to-baseline (baseline window before, threshold + 5 s rule
   after). Both boundaries reported; the freeze rule structure
   (>=5% difference decides) applies symmetrically.
3. **Runtime**: llama.cpp (CPU, -ngl 0) serving the same model
   family as FLM (gemma3:1b). Quantization: the GGUF quant FLM's
   checkpoint is closest to (recorded, labeled); exact-quant parity
   is NOT claimed — this is stated as an assumption with a
   qualitative fidelity note, not hidden.
4. **Equivalence check (pass criteria, not footnote)**: same input
   corpus (benchmarks/demo-data/), same max_tokens, and BOTH sides'
   output token counts reported. If outputs differ by >20% in token
   count, energy-per-task is not comparable — the run is reported as
   non-comparable rather than averaged. (Templates/greedy sampling
   to minimize divergence; divergence still expected from quant
   differences — that is why the check exists.)
5. **Trials**: >=3 per side, median ± IQR, same hygiene rules as the
   matrix (no cherry-picking, failures recorded).
6. **Honest-negative outcome is valid**: if the CPU counter proves
   untrustworthy for task-scale integration (counter wraps, noise
   beyond ±10% after the protocol's averaging), the deliverable is
   "E_cpu_per_task: not measurable on this host at ±10%; reason:"
   and the evidence pack keeps its labeled placeholder. This is a
   first-class outcome of this protocol, not a failure of it.
7. **Framing in the pack**: every comparison figure carries
   "NPU plane = amdxdna driver (excludes CPU/SoC orchestration);
   CPU plane = RAPL package-0 (includes it)" — asymmetric planes,
   asymmetric framing, stated on every appearance.

## Non-goals (unchanged)

No accuracy claims vs external metrology. No per-request CPU
attribution (task-level only). No second runtime beyond llama.cpp
without a stated reason.
