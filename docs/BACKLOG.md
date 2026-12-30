# Candidate backlog — xdna-trace ecosystem harvest

Requirements derivation lives in docs/REQUIREMENTS.md; this file tracks
status and queue only. Status authority: a candidate's **header line**
(SHIPPED / IMPLEMENTED / PARKED / OPEN / verdict) is the current truth;
narrative below it is the history that led there. Where a priority list
and a candidate status disagree, the candidate status wins.

Continuity file: every feature idea or separate-contribution idea surfaced
by the literature harvest lives here with its verdict, until it becomes a
spec or is rejected. Chat sessions are not artifacts; this file is. Each
candidate cites its evidence in
(section refs).
Nothing here is committed work — a candidate only moves to "spec'd" when
it has its own spec file in docs/ and the operator signed off.

Harvest status: COMPLETE — 14 of 14 references read; extraction
archive in git history (docs/research/, removed 2026-12-27).
[3][4][5][10][11][12][13][14]). Errata logged: 5+ vs the original
annotations across tiers. Spot-checks passed on headline numbers ([2]
38.05 TOPS, [3] ridge points 101.0/33.7/25.2 FLOP/B). Wave-2 inputs
came from the gap ledger (23/23 determinations, now in git history —
the former docs/GAPS.md no longer exists as a file).

Framing (operator, 2026-12-27): xdna-trace is the framing device for the
broader XDNA2 ecosystem research, not the only destination. Candidates may
target xdna-trace, the benchmarks/docs, upstream (amdxdna, Lemonade), or
standalone experiments — the host's NPU (Ryzen AI 7 350) is available for
testing. Every candidate names its use case; a candidate without one is
vetoed on sight (session precedent: the frame-spec detour).

## Next-iteration priorities (2026-12-27 re-rank, external-contributions-first)

*Partially superseded by the 2026-12-29 wave-1 outcome block below
(D2/D3 pre-flights); where the two disagree, the outcome block wins.*

Rationale: the tool is now credible (v0.11.0, 426 tests, validated
two-model scaling); the bottleneck moved from tool capability to
evidence quality and external-facing artifacts. Wave-2 audit inputs
(docs/GAPS.md) folded in.

1. **Baseline-stability diagnostic** (S) — sidecar detects/report
   pre/post quiescent drift; exceeds W2-15/W2-16 published practice;
   external-contribution candidate in itself.
2. **Frame additions**: DDR/memory frequency (or explicit absence)
   beside NPU clock + CAND-3 peak-basis line (S) — ships together.
3. **Two-stack finding → upstream FLM conversation** (M) — FLM at the
   DRAM wall vs open llama.cpp backend at 0.6% AIE utilisation
   (W2-18); needs a repro on their stack via xdna-trace; strongest
   ecosystem contribution available.
4. **DDR-frequency sweep** (M) — replaces the borrowed 50 GB/s
   constant with a measured curve; REQUIRED before any strong external
   wording of the wall claim (EnerInfer finding).
5. **SEP-2 decode writeup** (M) — two-model scaling data exists;
   promote after #4.
6. **FW_BUF_TRACE probe** (S, then M) — host kernel implements
   GET_ARRAY; un-parks the firmware-trace instrument.
7. Parked, unchanged: CAND-4, SEP-1, SEP-3 (until a claim needs them).

Process capitalization done this iteration: research brief templates
(dotfiles ~/.pi/agent/briefs/, commit d66c900); gap ledger
gap ledger (23/23 determinations, now in git history); model-comparison control recorded.

## Wave-1 survey synthesis — P4 catalog/demand (2026-12-29)

Two blind arms (deepseek-v4.1-flash = runs/survey-p4-a.md, kimi-k3 =
runs/survey-p4-b.md; scratch ephemeral). Convergent candidates are
high-confidence; divergent ones carried with single-arm provenance
noted. Source budgets respected (12/11 primary sources); scratch
files are NOT artifacts — the record below is.

### Run order (review 2026-12-29): D3 → D2; D1, D4 parked — OUTCOME: D3 done (shakedown
successful, layer-type boundary found, D5 spinoff); D2 blocked at
pre-flight twice (no vehicle on this host); D1/D4 RAM-gated.
WAVE-1 BINDING CONSTRAINT: this 11 GiB host gates every remaining
performance candidate AND the R3 two-stack vehicle (MAX 385-class
hardware would unlock D1, D2, and R3 simultaneously) — operator
decision, not an agent call.

### D1 — MoE short-prompt prefill inefficiency [ARMS CONVERGE — PARKED on this host]
- Mechanism hypotheses (differ — needs trace adjudication):
  fixed 208-job prefill chunks without weight amortization (arm A,
  extends our proven prefill-ramp finding) vs per-expert padded
  256-row GEMMs (arm B, FLM_DLL qwen3_6_moe_prefill.hpp, issue #710).
- Demand: FLM issues #636, #581, #547, #710.
- PARKED (review 2026-12-29): the proposed proxy traced
  qwen3.5-4b — a DENSE model that executes zero MoE expert GEMMs —
  so it cannot adjudicate the A-vs-B mechanism disagreement (fixed
  chunking vs per-expert padded GEMMs); it would only re-measure the
  already-proven dense prefill chunking. Actual MoE models (16–18 GB)
  are RAM-gated on this 11 GiB host. Revisit on a ≥32 GiB host or if
  a low-RAM MoE model lands in the catalog. Does not reopen the
  SHELVED #629 thread either way.

### D2 — Low-bit packed quant: host dequant/transcode, NPU idle [ARMS CONVERGE — UNADJUDICATED on this host]

- **Current verdict (2026-12-29):** no runnable vehicle exists here.
  Majorana-1 sits in unmerged PR #1304 (no catalog entry, no HF
  package); Inkling-2 downloaded but failed the memory guard (16.09
  GiB footprint on 11.32 GiB RAM, aborted at 6.10 GiB RSS / PSI
  mem 5.87%) — and stock Inkling-2 is Q4_K MoE, not a low-bit
  transcode model, so the re-target failed on quantization as well
  as size. Zero trace windows were captured; no interpretation
  rules fired. Unblock: a ≤~5 GiB low-bit packed model in the stock
  catalog, or a ≥32 GiB host. Harness ready:
  `benchmarks/bench_lowbit.py` (covariates ≥4 Hz + pre-registered
  rules). Details below are the dated pre-flight history.

- Mechanism: CPU AVX-512 dequant/transcode stages (Majorana-1
  1.716 bpw → Q4_K staging, issues #1255/#1269/#1304; Inkling-2 2-bit
  transcode, #1239) leave the NPU idle; q3_all prefill 278→87 tok/s
  cited (#1269 table).
- Host confound (review 2026-12-29): Majorana-1's 5.59 GB weights on
  11 GiB total / ~7.9 GiB available leaves little headroom for
  runtime + KV cache + transcode staging — RAM pressure itself
  produces NPU-idle gaps, the SAME signature as the hypothesized
  CPU transcode. Disk is NOT the constraint (328 GB free); RAM is.
- First test protocol (amended): verify Majorana-1 loads on FLM
  v1.0.16 after catalog refresh BEFORE budgeting the run; then trace
  packed-low-bit vs Q4_K decode/prefill WITH COVARIATES — per-core
  CPU utilization, /proc/pressure/io, swap activity. Interpretation:
  saturated CPU core(s) during NPU-idle windows → supports CPU
  transcode mechanism; low CPU + swap-in/IO stalls → memory pressure
  (confound confirmed, mechanism refuted on this host).
- Kill: NPU continuously busy (device-bound → different fix),
  overhead <10%, or the covariates attribute idle gaps to RAM
  pressure.
- Ecosystem note from the Inkling-2 pre-flight: `inkling-2-dflash2`
  is a 0.42 GiB NPU speculative-drafter companion — FLM ships NPU
  drafter infra, relevant to VISION Goal-1's spec-decode interest.
  Pre-flight evidence: runs/d2-lowbit-20261229{,-inkling}/
  (gitignored).

### D3 — MiniCPM-OCR job-shape shakedown [ARM B only — unconfirmed]
- Subject: hybrid-architecture multimodal VLM (MiniCPMOcrFor
  ConditionalGeneration; 18 linear_attention + 6 full_attention
  layers + vision encoder) — NOT a "non-LLM workload". Its value is
  new operator/job shapes (linear-attention recurrence + vision
  pipeline) for the instrument.
- Runtime facts (verified 2026-12-29): FLM runtime is v1.0.16 at
  ~/.cache/lemonade/bin/flm/npu/flm (1.0.13 in BACKLOG previously
  was the config.json stamp, an error); the CLI exposes NO host/NPU
  placement, offload, or per-layer device flag (--help audited) —
  the "force placement" leg is dropped unless a real toggle surfaces
  (env var / build flag — locate first, else drop).
- First test (amended): run STOCK placement at 512/2048/8192-token
  inputs; trace submit/device splits + job shapes; assess whether
  xdna-trace job-shape/correlation reports make sense on
  linear-attention + vision pipelines.
- Honest framing (review 2026-12-29): this is an instrument-
  generalization SHAKEDOWN — cheap, low-RAM-risk, broadens the
  tool's demonstrated range — not the strongest shot at an upstream
  performance patch. That is D2.
- Kill: correlation/job-shape reports unusable on this pipeline
  (instrument finding, still worth recording) or no analyzable
  crossover.

### D4 — Long-context BD replay ceiling [ARM A only — unconfirmed]
- Mechanism: replay chunks scale with context; 10-bit BD 1024-chunk
  descriptor saturation (#767 open). Host-gated: RAM for larger
  contexts.
- First test: trace <=8k-context prefill job counts vs length.
- Weakest demand evidence of the four; carry, don't prioritize.

### Also recorded (negative/secondary)
- #246 model-conversion tooling gap = docs/tooling, SECONDARY.
- #661 embedding quality collapse = correctness, not perf; out of
  scope for the optimization bar.
- Local FLM catalog is stale vs upstream (no MoE/low-bit models
  installed) — any D1/D2 run needs a catalog refresh (download time,
  disk: 11 GiB host constraint).

## xdna-trace candidates

### CAND-1 — Driver-queue vs device-time split — SHIPPED 2026-12-27
- Implemented: commits 8ec5454 + 997be95; spec docs/DESIGN.md §CAND1;
  glm-5.4 review approve-with-nits, nits fixed; 333 tests pass.
  Real-capture validation: anomaly tripwire fired on the 120 s capture
  (2 fence-without-sent) — plausible trace-cmd event loss; per spec,
  'report this trace'.
- Source: extraction archive §[7] (git history) (tracepoint inventory; `sent to device`
  phase, already captured by parse.py, unused by report).
- Use case: blame a slow token to host submission (run→sent) vs
  device/firmware (sent→fence); RESULTS.md workflow step 2.
- Cost: report arithmetic only; no new capture. Pass-B semantics
  (HARVEST-DIFF §2): "sent to device" is emitted unconditionally
  (also on submit error) — treat as attempted-submit; "signaling
  fence" is handler entry, before dma_fence_signal; job-free op is
  lossy (forced DEFAULT_IO).
- Verdict: SHIPPED (the SPEC-NOW green-light of 2026-12-27 was
  consumed same-day; see header).

### CAND-2 — Operator-metadata roofline bounds (memory-bound vs compute-bound) — IMPLEMENTED (v1.1 + v1.2); H1 CONFIRMED, two models
- Header corrected 2026-12-29: the body below accumulates the history
  (first H3 verdict invalidated, then H1 twice, then the second-model
  scaling check); the current verdict is the SCALING LAW CONFIRMED
  result near the bottom of this block. R_agg 1.24–1.26 (qwen3.5-4b)
  and 1.01–1.12 (gemma3-1b) — both at the DRAM wall, tok/s ≈ BW/blob
  as a measured planning rule. Stale preliminary readings (H3 5.5,
  the wrong-model artifact) are retained below as provenance, not as
  verdicts.
- Implemented: commits eba48d6 (superseded) + 4fa1811 (amendment v1.1);
  spec docs/DESIGN.md §CAND2. glm-5.4 review REJECTED the first verdict
  path (C1 bracket double-count 1.62x, C2 void per-layer matching,
  C3 gate-vs-H3 conflict) — amendment implements the aggregate path:
  R_agg = T_token / sum floors, de-queued brackets, bundled gate,
  physical gate direction. 409 tests pass.
- Preliminary measured result (placeholder metadata, DISCLOSED as
  such): R_agg ~5.5 on the 200tok gemma3-1b capture; full-blob floor
  estimate ~4.0 — H3 direction: neither published floor explains
  decode; effective BW ~12.6 GB/s vs 50 microbenchmarked. Real
  verdict awaits authored per-layer metadata (count-exact instances,
  real FLM byte-widths) and the residual-path instruments.
- E4 residual triage (2026-12-27): firmware mailbox bracket = 12.6%
  (200tok) / 4.4% (stream-100tok) — firmware IPC EXONERATED; CAND-5
  parked with measured justification (submit p50 0.024 ms, ~0.1%).
- CORRECTION (same day, provenance check): both correlated captures
  are qwen3.5:4b (SSE model field), NOT gemma3-1b — the interim "ERT
  executes at ~1/4 bandwidth" hypothesis was a wrong-model artifact
  and is RETRACTED. With authored qwen3.5-4b metadata
  (meta/qwen35-4b.meta.yaml; dims from FLM config.json, blob
  2750560152 B, dtype 0.667 B/param measured blob/params):
  clean-200tok → **H1 (DRAM-bound), R_agg 1.26**, tok/s anchor 1.34
  within gate — the operator's memory-bound prior is CONFIRMED for
  this model at blob granularity (pre-registered band). q4nx format
  since documented: FLM dev kit open-sourced (ROCm/flm-dev-kit:
  Q4NX converter source, q4_npu_eXpress.hpp, dequant.xclbin
  Dequant_Q4_0_w128x512 — 4-bit in DDR, dequantized on-NPU),
  validating the floor premise.
- stream-100tok ANOMALY RESOLVED (2026-12-27): the H3 3.67 reading
  was a span-bookkeeping artifact, not hardware. FLM usage telemetry
  (SSE usage chunk) shows decoding_duration 6.79 s = 14.72 tok/s —
  IDENTICAL to clean-200tok's 14.78 tok/s. Decode finished ~7.1 s
  into the 21.2 s span; the idle tail (14 SSE pings ~1/s = 14 s)
  contributed 797 jobs claimed by the no-pid-filter join. Verified:
  jobs in the decode window = 308 → 3.08 jobs/token vs clean's 3.17.
  Both captures agree: decode 67.7–67.9 ms/token vs 55 ms DRAM floor
  → R ≈ 1.24 — H1 confirmed TWICE independently. Tool follow-up
  (spec-worthy): Bound/T_token should prefer server decoding_duration
  telemetry (SSE usage chunk) over raw span duration when present.
- SECOND-MODEL CHECK COMPLETE (2026-12-27, gemma3-1b, commit
  meta/gemma3-1b.meta.yaml + runs/gemma1b-scaling-20261227 capture):
  pre-registered floor 24.6 ms/token (blob 1229131768 B / 50 GB/s).
  Measured: 24.9 ms/token FLM telemetry (40.2 tok/s) -> R 1.01; tool
  span-based R 1.12. RESULTS.md cross-check 39.3 tok/s -> R 1.03.
  SCALING LAW CONFIRMED: two models, two architectures (qwen3.5-4b
  hybrid linear+full attention R 1.24-1.26; gemma3-1b plain GEMM
  transformer R 1.01-1.12), two blob sizes (2.75 GB / 1.23 GB), one
  runtime — both at the DRAM weight-streaming wall. tok/s ~= BW/blob
  is now a measured planning rule for the FLM stack on Ryzen AI 350.
  Caveats: n=1 trial per model (RESULTS.md 3-trial protocol not run);
  blob/param ratios differ (qwen 0.667 vs gemma 1.23 B/param — gemma
  likely Q4 layers + bf16 embedding, decomposition unverified);
  qwen capture clocks 1267 MHz vs gemma 1106 MHz (disclosed, floor
  uses fixed BW basis).
- Tool follow-up queued: telemetry-first T_token (FLM usage
  decoding_duration > span) — the gemma run shows span-based T_token
  27.48 vs telemetry 24.9 ms; the anomaly lesson applies generally.
  FLM_DLL engine sources (public) remain the reference if any future
  anomaly points at runtime internals.
- Firmware-trace instrument UN-PARKED CANDIDATE (2026-12-27): Exa
  dashboard audit (queries.md) found the mainline UAPI now carries
  FW_BUF_TRACE/FW_BUF_LOG (was "no in-tree consumer" at Tier-1
  review; patch lists.openwall.net/linux-kernel/2025/10/16/1530).
  Feasibility on host kernel = capability probe (doctor-style), then
  payload-format reverse-engineering. Would answer the E4 residual's
  in-job questions directly if the firmware emits per-phase trace
  packets.
- Source: extraction archive §[1] (git history) +
  §[2] (system model Eqs. 6–10, DRAM BW ≈50 GB/s XDNA2, ARI sweep).
- Use case: THE memory question — classify jobs/request spans as
  memory-bound vs compute-bound when the operator supplies layer dims +
  dtype; decode-is-memory-bound is currently a labeled hypothesis ([2]
  leaves GEMV to future work); this measures it.
- Cost: new optional metadata input + disclosed bounds computation;
  model omissions (firmware, DRAM latency, NoC) must be stated.
  Tier 3–4 amendment: metadata should optionally include fusion/design
  provenance (layer-by-layer vs fused, which memory level intermediates
  live in) — [3] Table 2 shows the binding level (shim 101.0 vs MemTile
  33.7 vs compute 25.2 FLOP/B ridge on XDNA2) depends on it.
- Verdict: SPEC-NEXT (directly serves the bottleneck question).

### CAND-3 — Peak-basis disclosure in frame (amendment to FRAME-SPEC)
- Source: extraction archive §[1] Table 1/2 + §[2] peak bases (1.0/1.8 GHz;
  note [1] used 1.65 GHz — bases disagree between papers, which is itself
  the argument for disclosing ours).
- Use case: publish cores × MMAC/cycle × clock formula + basis next to our
  clock p50 so anyone can compute peaks from our occupancy numbers.
  Disclosure, not a FLOPs claim; rides along with any next frame change.
- Verdict: CHEAP-ADD to the next frame-touching change.

### CAND-4 — QUERY_HW_CONTEXTS / QUERY_AIE_LOAD probing in record
- Source: extraction archive §[8] (per-hwctx migrations/preemptions/errors;
  load_percent snapshot).
- Use case: lane interference on shared machines; driver-side busy%
  cross-check.
- Verdict: PARKED — new privileged ioctl surface for a problem this host
  doesn't have (single workload). Fires if we ever trace multi-tenant.

## Separate contributions (not xdna-trace features)

### SEP-1 — Re-instrumented hardware-trace validation lane
- Source: extraction archive §[2] (trace unit = compile-time IRON
  instrumentation → ShimTile DMA → XRT host BO; cannot attach to
  production workloads).
- Use case: calibrate how much of a production job's sent→fence span is
  DMA vs compute on MATCHING shapes (build controlled GEMM designs with
  enable_trace, compare against xdna-trace spans of the same shapes).
  Reframes FURTHER_READING's "second capture lane" — not attachable to
  Lemonade/FLM; that erratum is recorded.
- Verdict: PARKED — heavy; only when calibration blocks a claim.

### SEP-2 — Decode memory-bound measurement (GEMV gap)
- Source: extraction archive §[2] (GEMV explicitly future work; decode
  M≈1 mapping labeled hypothesis).
- Use case: the ecosystem claim "decode is memory-bound on XDNA2" is
  currently unmeasured in the literature; CAND-2 metadata + our captures
  could produce the first measurement — candidate standalone writeup or
  bench-markdown contribution to [2]'s authors / MLIR-AIE community.
- Verdict: OPEN — depends on CAND-2 existing first.

### SEP-3 — Job-shape fingerprint calibration (fused vs unfused)
- Source: extraction archive §[3] (fusion level changes jobs-per-request
  and binding level), §[11] (STEEL prefill design), §[13] (MLIR-AIR
  155-line MHA, 373 vs 834 µs incl. dispatch) — plus the host NPU.
- Use case: run controlled fused/unfused IRON/MLIR-AIR workloads on the
  host NPU, capture with xdna-trace, and test whether job counts/lanes/
  duration-scaling can fingerprint which mapping class ran — turning the
  synthesis addendum's "hypothesis pending controlled measurements" into
  a measured result. Feeds CAND-2 and possibly an upstream writeup.
- Verdict: OPEN — first concrete use of the host-NPU testing capability;
  needs a small spec (which designs, how many shapes, success criteria).

### SEP-4 — Cross-paper calibration note (clocks and bases disagree)
- Source: LITERATURE-NOTES errata: [1] 1.65 GHz vs [2] 1.8 GHz XDNA2
  peak basis; [14] repeats "grid not public" + 1.5 GHz + 10–12 MB SRAM,
  contradicting public geometry and [6]; [10] omits warmup; [2]
  system-level numbers are 100-run wall-clock averages incl. dispatch.
- Use case: a short standalone note (blog/upstream mail) documenting
  that XDNA2 performance claims in the literature carry incompatible
  peak bases — the exact CAND-3 discipline, pointed outward. Positions
  xdna-trace's frame disclosure as the fix.
- Verdict: OPEN — cheap, writing-only; do after CAND-3 so the tool
  practices what the note preaches.

### CAND-5 — Per-job fixed-overhead intercept in report
- Source: pass B only, found twice independently (A1 §4 ~3 µs/tile
  calibrated overhead term; B8 §5 small-job crossover where launch+
  transfer+mailbox dominates). Surfaced by HARVEST-DIFF §4.
- Use case: separate device time from fixed host/mailbox/setup cost —
  "the NPU is slow" vs "the path to the NPU is slow"; audit A1's
  overhead calibration against our captures. Includes a doctor-style
  per-machine capability probe for the sensor ABI (settles the B8
  "no AMD power info" contradiction empirically).
- Verdict: candidate — spec after CAND-1 (needs its bracket).

### MON-1 — Live NPU monitor lane vs existing FOSS monitors [PENDING SCOPE]

- **Survey correction (2026-12-29, operator caught the miss):** the
  landscape is THREE XDNA monitors, not two. **lhl/amdtop** (112★,
  Rust, crates.io + AUR, Apache-2.0) is the category leader —
  nvitop-style CPU/GPU/NPU TUI on libamdgpu_top, NPU utilization via
  DRM fdinfo `drm-engine-*` counters, process table, driver/parser
  compatibility docs (refs.bib `lhl2026amdtop`). Maintainer quiet
  since 2026-07; 4 community PRs open unanswered. Then
  boxwrench/xdna-top (41★, Python, CI, pushed 2026-10-18,
  `boxwrench2026xdnatop`), then mcolsen/nputop (5★, dormant since
  2026-09, quality external PR closed unmerged,
  `mcolsen2026nputop`). All three solo-maintained and quiet/aging;
  none attempt evidence generation.
- **Methodology note (recorded so the miss is not repeated):** the
  first survey searched artifact names ("nputop", "npu-top") instead
  of the category, and the one GitHub API query sorted by updated
  with a page cap that dropped amdtop (quiet since July). Landscape
  surveys must: search category keywords + topics sorted by STARS;
  snowball one hop through each hit's README credits/links; log the
  exact queries including null results; and take a second pass with
  different phrasings before declaring coverage. Applied to the
  paper corpus but not the tool landscape — that asymmetry is the
  failure.
- **Signal architecture note:** amdtop issue #9 ("NPU shows 0% on
  in-tree amdxdna") shows the live-monitor lane's structural pain —
  in-tree amdxdna lacks the fdinfo engine counters the DKMS builds
  expose, so utilization gaps open between driver variants. Our
  tracepoint-based lane reads in-tree ftrace events directly and
  does not face that gap.
- Doc posture: "amdtop or xdna-top for live visibility; xdna-trace
  for evidence."
- hiasihaho's unmerged nputop PR #1 documents the sensor ABI
  (GET_INFO param 4: amd_pmf NPU metrics — per-column busy %, package
  power, unitm SI scaling, silent truncation instead of ENOSPC,
  HAVE_7_0_amd_pmf_get_npu_data gate). Harvested as ABI knowledge;
  NOT used as a code source (PR predates the repo's LICENSE file —
  licensing provenance unclear). TOPS-as-headline in nputop tracks
  clock, not load: a capacity metric misread as utilization.
- What no monitor does, and what xdna-trace uniquely has: energy
  attribution (mJ/request, J/token), request↔job correlation via the
  Lemonade journal, streaming capture to Perfetto, evidence
  discipline (doctor, locks, PROTOCOL), pre-registered verdicts.
- Options: (a) contribute upstream to a monitor — de-prioritized:
  all three show solo/dormant maintainer patterns and (for nputop)
  zero merge throughput; revival condition: visible maintainer
  throughput first; (b) shared telemetry substrate — extract the
  sensor-sampler/tracepoint parser into a library our tools consume;
  monitor adoption optional, never a gate; (c) separate `xdna-smi`
  tool — weakest, redundant with amdtop/xdna-top; (d) R3 two-stack
  contribution remains the VISION-anchored lead under the
  Optimization bar.
- Constraint recorded: this host (14 GiB post-reclaim, single NPU)
  shapes every performance candidate; MoE subjects stay RAM-gated.
- Verdict: PENDING SCOPE — R3-vs-substrate decision, operator call;
  blocks no other candidate. Pre-flight for R3 still owed: verify the
  llama.cpp/OllamaAMDNPU XDNA2 backend actually builds and runs
  today (the ~0.6% figure cites a community changelog, not a fresh
  repro).

## Rejected / vetoed
(none yet)

## Decision log
- 2026-12-27: frame disclosure shipped (commits e26d648, 71c4ea4,
  15b9f87); spec peak-refusal rationale corrected from "grid not public"
  to "trace carries no FLOPs" after primary-source read of [9]
  (commit 93b211f). Operator rule adopted: agent selection is the
  operator's call; primary source before digest; candidate without use
  case is vetoed.
- 2026-12-27: harvest complete (14/14). Tiers 1–2 + 3–4 delegated to
  builder (opencode deepseek-v4.1-flash; Tier 1 initially ran spark —
  operator corrected agent selection, builder directed thereafter).
  BACKLOG.md is the continuity artifact: this session accumulates and
  triages; specs are farmed out, reviewed here, then committed.
- 2026-12-27: pass B (blind, second family) run per operator direction —
  ember-builder (opencode-go/muse-ember-1.1; new producer-contract agent
  definition after the reviewer-role agent correctly declined to
  produce). HARVEST-DIFF.md written by the session (agreed division:
  diff is judgment work, kept in-session). CAND-1 amended with pass-B
  semantics; CAND-5 added; CAND-2/CAND-3 confidence raised by
  independent convergence.

## Decision log (continued)

- 2026-12-29: FLM short-prompt prefill ramp KILLED as contribution
  candidate. Validity re-run on current FLM v1.0.17 (qwen3.5:4b,
  n=3/cell): ramp persists in shape (583 tok/s @139 tok vs 1772
  plateau) but v1.0.15 already improved short-prompt prefill 2.9x
  (202->583, matching their release note); absolute cost of the
  pathological regime is now ~0.24 s — no user pain, maintainers
  actively iterating. Measurement via flm v1.0.17 serve API
  (prefill_duration_ttft), /tmp binary, host Krackan 350. R3 already
  killed earlier this session (vehicle dormant 9 months, Strix-Halo-
  only xclbins, CPU-parity design goal). Consequence: Goal-1 has no
  live contribution candidate on this 14 GiB host — the remaining
  actionable deficiency (#710 MoE dispatch, evidence-complete,
  unanswered) is RAM-gated. Optional below-bar action parked: #636
  framing comment carrying the CAND-2 decode-wall result.
