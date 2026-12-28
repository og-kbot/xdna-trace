# Gap ledger — controlled evaluation of reference coverage

Purpose: auditable cross-source gap accounting. Every reference in
FURTHER_READING.md gets exactly one row. Rows are extracted from the
committed sections in docs/LITERATURE-NOTES.md (pass A/B and wave-2)
— this ledger adds no claims of its own. "Gap identified: YES" means
the source exposes a measurement/capability the AMD XDNA2 NPU
Lemonade/FLM ecosystem lacks AND that xdna-trace (or a sibling
contribution) could plausibly fill. "Knowledge only" is a recorded
outcome, not an absence.

Rubric (fixed 2026-12-27, before remaining reads; same six questions
per read): (1) what does it measure that we don't; (2) methodology vs
ours; (3) specific-claim scrutiny; (4) ecosystem gaps exposed;
(5) impact on floor/protocol constants; (6) feature candidate with
use case. Effort classes: S (< 1 day), M (days), L (weeks+).

Status legend: DONE-READ (section in LITERATURE-NOTES) / QUEUED /
SKIP-NONPAPER (light treatment only) / PROBE (code/システム task).

## Wave-2 reads (completed under this framework)

| Ref | Source | Measures that we don't | Gap? | Adopt? | Candidate + effort | Verdict |
|---|---|---|---|---|---|---|
| W2-15 | ViT per-operator energy, HX 370 (Applied Sci '26) | Per-operator CPU/iGPU/NPU energy via isolated loops (userspace trace cannot attribute) | YES — per-operator energy attribution absent in ecosystem | PARTIAL — idle-subtraction method compared; their baseline drifted 51%/session, ours is per-request return-to-baseline (stronger) | Isolated-operator calibration experiment feeding CAND-2 floors (M); sidecar baseline-stability diagnostic (S) | Reference + 2 candidates |
| W2-16 | MLPerf power methodology, Ryzen AI (IPDPS-W '26) | Standardized MLPerf bridge on Windows; latency-constraint sweep | YES — no Linux/LLM MLPerf-class harness with NPU attribution exists | PARTIAL — dual absolute/baseline-subtracted energy reporting; baseline-stability disclosure (they have neither) | Baseline-stability diagnostic (S, same as W2-15 — merged candidate) | Reference + merged candidate |
| W2-17 | EnerInfer (arXiv 2606.23001) | Joint NPU+DDR DVFS grid on phones/laptop (no AMD hw; no GB/s; cannot split BW vs power) | YES — DDR-frequency sweep for the floor basis does not exist in literature; 50 GB/s is an operating-point value | PARTIAL — qualifies the wall claim per clock state; their QoE metric (deliberately lowered tok/s floor) is orthogonal | Frame: disclose DDR/memory frequency (or absent) beside NPU clock (S); DDR-frequency sweep experiment (M, defines our floor curve) | Reference + 2 candidates |

## Cross-source synthesis (wave-2, the auditable version)

1. **Energy attribution**: no ecosystem tool attributes energy per
   operator or per request from userspace on Linux — our per-request
   return-to-baseline integration is already ahead of both papers'
   package-level subtraction; the upgrade path is a baseline-stability
   diagnostic (S) → external-contribution candidate.
2. **Floor basis**: the 50 GB/s constant is an operating-point value;
   the DDR-frequency sweep (M) is the defined experiment to replace
   the borrowed constant with a measured curve. Until then, "at the
   wall" must be stated per captured NPU/DDR clock state (frame
   addition, S).
3. **Per-operator attribution**: only achievable via isolation
   benchmarks (M) — out of userspace-trace scope; documented boundary.

## Original harvest (14 refs) — backfilled compact rows

Extracted from pass A/B sections in LITERATURE-NOTES.md. Gap
determination uses the pre-wave-2 (weaker) standard: "measurement or
capability the ecosystem lacks" — several were acted on this session,
marked SHIPPED.

| Ref | Gap? | Candidate | Status |
|---|---|---|---|
| [1] AIE-ML analytical models | YES — floor math needs shape metadata we didn't have | CAND-2 bound classification | SHIPPED (v0.11.0) |
| [2] GEMM across generations | YES — BW basis + measured two-model reference points | CAND-2 floor basis; SEP-2 decode writeup | SHIPPED / OPEN |
| [3] FlashAttention case study | YES — fusion level ↔ jobs/token mapping unmeasured | SEP-3 job-shape fingerprint calibration | OPEN |
| [4] IRON | Knowledge — explains job structure provenance | none | Knowledge only |
| [5] MLIR-AIE compilation stages | YES — trace_config stage-5 path undocumented in specs | Context for SEP-1 | Knowledge only |
| [6] kernel amdxdna docs | YES — tracepoints undocumented upstream | amdxdna doc patch | SHIPPED (under review, dri-devel) |
| [7] aie2_ctx.c tracepoints | YES — sent-to-device split unused by any tool | CAND-1 submit/device split | SHIPPED (v0.11.0) |
| [8] UAPI header | YES — QUERY_HW_CONTEXTS/AIE_LOAD unprobed; FW_BUF types | CAND-4 (parked); FW_BUF probe | Parked / UN-PARKED (see below) |
| [9] AIEHalide | YES — disclosure discipline absent from our reports | Frame disclosure (definitions, peak-basis refusal) | SHIPPED (v0.11.0) |
| [10] SC26 VLIW poster | YES — peak/basis disclosure practice | CAND-3 peak-basis line | OPEN (S) |
| [11] STEEL | Knowledge + workload target | Lane-skew validation workload | OPEN |
| [12] GAMA (Versal) | NO — methods Versal-specific | none | Knowledge only |
| [13] MLIR-AIR | Knowledge — design-level trace lane ≠ amdxdna | none | Knowledge only |
| [14] CIDR DBMS | NO — no decode loop, geometry claims errata'd | none | Knowledge only |

## Wave-2 additions — pending under this framework

| Ref | Source | Status | Plan |
|---|---|---|---|
| W2-18 | OllamaAMDNPU community changelog | QUEUED (SKIP-NONPAPER, light) | Compare their findings (0.6% AIE utilisation, decode misattribution) against ours; contact candidate |
| W2-19 | HPEC '25 performance-energy characterization | DONE-READ | Measures: TTFT/TPOT, EDP, CNN batch sweeps, hybrid NPU-prefill/GPU-decode; no per-phase energy split, power method/domain undisclosed. Gap? NO (knowledge only; lacks what we have). Adopt? NO (EDP undefined/fixed-100-token; power method unstated; hybrid result non-transferable). Candidate: none — knowledge only. Verdict: reference + cautionary methodology example |
| W2-20 | AMD Vitis AI power methodology | QUEUED (SKIP-NONPAPER, light) | Rail-level reference for validating sensor-ioctl figures |
| W2-21 | NPU ML training on client (arXiv 2504.03083) | DONE-READ | Measures: GPT-2 124M GEMM-only fine-tuning via IRON/MLIR-AIE bare-metal tile-level kernels + XRT 2.18.0 on Phoenix XDNA1 (Ryzen 9 7940HS), 2.8–3.1× GEMM, 1.7×/1.2× e2e FLOPS/s, 1.4× FLOPS/W battery (whole-system battery `power_now` at 4 Hz); no tracepoints/job attribution, no DRAM bandwidth, no NPU clock, no XDNA2. Gap? NO — knowledge only (no measurement/capability our Linux XDNA2 userspace path lacks; confirms training gap is tooling not silicon; tile-level observability is a different layer than amdxdma tracepoints). Adopt? NO (compute-bound GEMM regime, not decode streaming; weaker energy method; out-of-tree XRT on XDNA1). Candidate: none — knowledge only. Verdict: reference + ecosystem-gap context (client NPU training remains research prototype; no production/Linux training stack to trace)
| W2-22 | Mainline FW_BUF_TRACE UAPI | QUEUED (PROBE) | Host-kernel capability probe (doctor-style); if present: payload-format reverse-engineering → E4 in-job questions |
| W2-23 | DeepWiki xdna-driver | SKIP-NONPAPER | Verify-against-source reference only; no read |
