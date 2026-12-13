# PROTOCOL-COMPARISON: CPU-vs-NPU-vs-iGPU baseline (v0.9.0) — DRAFT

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
   family as FLM (gemma3:1b). Quantization PINNED: **Q4_K_M**; every
   run records the GGUF filename + hash, llama.cpp version, and the
   exact flags (`-t` thread count, `--parallel`). Pinning does not
   claim parity — it makes the non-parity REPRODUCIBLE. (Unpinned
   thread count alone swings package energy 2-3x; PR12 review.)
4. **Equivalence check (pass criteria, not footnote)**: same input
   corpus (benchmarks/demo-data/), same max_tokens, and BOTH sides'
   output token counts reported. If outputs differ by **>10%** in
   token count, energy-per-task is NOT comparable — the run is
   reported as non-comparable rather than averaged. (The 20%
   tolerance spent the entire ±10% precision budget before
   measurement noise; PR12 review.) BOTH figures are reported:
   energy-per-task (fleet-formula input) and energy-per-token
   (survives small output divergence). Greedy sampling to minimize
   divergence; divergence from quant differences is expected — that
   is why the check exists.
5. **Trials**: 1 warmup trial + >=3 measured trials, median ± IQR,
   same hygiene rules as the matrix (no cherry-picking, failures
   recorded). The warmup trial (trial 0) is run and discarded BEFORE
   measurement begins, always — cold-start effects (first-touch page
  -ins, lazy graph init) are a known physical phenomenon, not a data
   point (PR14 review). NO measured trial may be discarded after
   seeing its data, for any reason — outlier rejection is post-hoc
   and prohibited. (The 2026-12-12 first run predates this rule and
   stands as recorded: median of 3, cold-start outlier honestly
   labeled.)
6. **Background-load control (named, PR12 review)**: RAPL
   package-0 measures EVERYTHING on the package; the NPU side is one
   driver plane. Every trial therefore requires: no other user load
   during the run, AC power, same boot session, and a baseline
   window taken IMMEDIATELY before each trial — so the "your CPU
   number included a browser update" objection is pre-answered.
   (Renumbering: honest-negative becomes 7, framing 8.)
7. **Honest-negative outcome is valid**: if the CPU counter proves
   untrustworthy for task-scale integration (counter wraps, noise
   beyond ±10% after the protocol's averaging), the deliverable is
   "E_cpu_per_task: not measurable on this host at ±10%; reason:"
   and the evidence pack keeps its labeled placeholder. This is a
   first-class outcome of this protocol, not a failure of it.
8. **Framing in the pack**: every comparison figure carries
   "NPU plane = amdxdna driver (excludes CPU/SoC orchestration);
   CPU plane = RAPL package-0 (includes it)" — asymmetric planes,
   asymmetric framing, stated on every appearance.

## Amendment v0.9.0: iGPU column (pre-registered BEFORE measurement)

Written 2026-12-14, before any iGPU number exists on this branch.
This amendment is committed first; the harness code follows it.

- **Backend pinned: Vulkan.** llama.cpp's Vulkan backend on the
  Radeon 860M iGPU (Mesa RADV driver). HIP/ROCm is explicitly
  **out-of-scope** for this column: ROCm user-space on this APU adds a
  second, non-upstream driver stack whose power/reporting behavior we
  would have to re-validate, and Vulkan is the baseline backend the
  llama.cpp project ships for exactly this class of hardware. One
  backend, one rationale, no backend-hopping after seeing numbers.
- **Plane statement (pre-registered, non-negotiable):** the CPU and
  iGPU columns share the SAME measurement plane — RAPL package-0
  (`intel-rapl:0` energy_uj), because the Radeon 860M is powered from
  the same package domain as the Zen cores. Their delta is therefore
  **iGPU-vs-cores efficiency within one package budget**, not a
  cross-plane comparison. The NPU column remains the asymmetric
  amdxdna driver plane (excludes CPU/SoC orchestration); that
  asymmetry statement is unchanged from the sections above.
- **Pins recorded before measurement** (and repeated in RESULTS.md):
  - llama.cpp: version + build (built from the same v1.1.1 source
    tag as the CPU run, with `-DGGML_VULKAN=ON`, so the only delta vs
    the CPU pin is the backend),
  - RADV/Mesa version from `vulkaninfo --summary`,
  - Vulkan device name (`ggml_vulkan` init line from the server log),
  - model: SAME gguf as the CPU/NPU runs,
    `gemma-3-1b-it-Q4_K_M.gguf`, sha256
    `8ccc5cd1f1b3602548715ae25a66ed73fd5dc68a210412eea643eb20eb75a135`,
  - server flags: `--parallel 1 -c 8192 --temp 0.0` (greedy), all
    layers on GPU (`-ngl 99`), device selection documented in the run
    report (`GGML_VK_VISIBLE_DEVICES` or `--device`, whichever is
    used).
- **Smoke gate**: 1 trial must clearly beat the CPU run's throughput
  (CPU reference: median wall/task 4.8 s, ~217 tok/task) before any
  full measurement. If ggml-vulkan silently falls back to CPU
  compute, the iGPU column is reported as not viable on this stack
  and the measurement stops there. That is a first-class outcome.
- **Equivalence gate** unchanged (±10% token sums vs the CPU run's,
  greedy numerics may differ across backends — report the actual
  delta either way). Trials/warmup/trim/background-load discipline:
  unchanged, mirrored from the CPU harness.

## Amendment v0.9.1: embeddings class (pre-registered BEFORE measurement)

Written before any embeddings number exists on this branch. Committed
FIRST; the harness (`benchmarks/embed_baseline.py`) follows it.

- **Models pinned per backend.** NPU: Lemonade/FLM checkpoint
  `embed-gemma:300m` (served id `embed-gemma-300m-FLM`, recipe `flm`,
  labels `["embeddings"]`; FLM does not expose its internal
  quantization — recorded as unknown). CPU and iGPU: the only GGUF
  published for this model,
  `ggml-org/embeddinggemma-300M-GGUF` → `embeddinggemma-300M-Q8_0.gguf`,
  sha256 `b5ce9d77a3fc4b3b39ccb5643c36777911cc4eb46a66962eadfa3f5f60490d63`.
  **Exact weight parity across backends is NOT achievable** (the NPU
  quant is not publishable by FLM). The equivalence is therefore
  defined as: same model family (Gemma EmbeddingGemma), same size
  class (300M), same output dimension (768, verified on every backend
  before measurement). This statement is repeated on every figure and
  table in RESULTS.md. Pins: llama.cpp builds = the same two builds as
  the summarization columns (`/usr/bin/llama-server`, CPU-only, and
  the `GGML_VULKAN=ON` build; both 1.1.1-dev build 12977,
  commit 1579b02545); server flags `-c 2048 -b 2048 -ub 2048
  --parallel 1 --embeddings`, iGPU additionally `-ngl 99`; FLM flags
  not exposed (server-side, recorded as unknown). One server live at
  a time (background-load discipline).
- **Equivalence gate (pass criteria, pinned before data):** same
  documents (the 10 files in `benchmarks/demo-data/`,
  the transcript corpus — raw transcripts, not the chat JSON
  payloads; see REPRO-CPU.md corpus table, no new content), same dimension, and
  a cosine spot-check of the iGPU and NPU embedding sets against the
  CPU reference: **mean cosine >= 0.99** required for comparability.
  Justification: backend-only numeric differences (accumulation
  order, quantization of an otherwise identical model) perturb
  L2-normalized embeddings by well under 1e-3 — 0.99 leaves ~100x
  headroom while still catching a wrong model, wrong pooling, or a
  normalization mismatch (those fail at ~0.7-0.9). Applied to iGPU vs
  CPU as a hard gate (identical GGUF, only backend numerics differ);
  applied to NPU vs CPU with the caveat that the NPU quant differs,
  so a failure there is recorded as "equivalence not demonstrated
  cross-quant", not as hardware error.
- **Plane statement (unchanged asymmetry):** the NPU column =
  amdxdna driver plane (asymmetric, excludes CPU/SoC orchestration);
  the CPU and iGPU columns = RAPL package-0 (shared plane; same
  statement as the iGPU summarization amendment above).
- **Metrics pinned:** docs/sec (corpus wall / 10) and mJ/doc
  (trial energy / 10), per batch size in {1, 4, 8}; median + IQR
  over >=3 measured trials after 1 discarded warmup trial per cell.
  A batch-B trial = the 10 docs sent as ceil(10/B) concurrent
  requests of B inputs each.
- **Batch-scaling pre-registration:** the summarization-class
  finding — FLM serializes concurrent requests (wall 3.8 -> 16.0 ->
  32.3 s at batch 1/4/8; no batch correction in the fleet formula) —
  is re-checked here. Verdict recorded either way: confirms, refutes,
  or partial (throughput gain present but sublinear).
- **Valid failure outcome:** "FLM embeddings endpoint not usable for
  batched measurement" is a first-class outcome; the column stops
  there and is recorded as such.

## Non-goals (unchanged)

No accuracy claims vs external metrology. No per-request CPU
attribution (task-level only). No second runtime beyond llama.cpp
without a stated reason.

## Amendment v0.10.0: machine-state contrast experiment (pre-registered BEFORE measurement)

Written 2026-12-13 (WO-2). Committed FIRST; the runs follow it. No
run of this experiment exists at commit time.

**Background.** The WO-3 fresh-eyes reproduction measured CPU
embeddings batch-1 at 26.0 kJ/10 docs vs the recorded 33.6 kJ
(-22.7%, outside the ±15% task-level window), tight trial IQR, wall
~18% faster. Contamination is ruled out by timestamps (sessions are
cleanly separated). The repro's single MHz/governor snapshot at
session start is *consistent with* a CPU frequency/thermal machine-
state difference, but does not prove it. Attribution was recorded as
OPEN in the ledger.

**Experiment.** 3-trial CPU embeddings batch-1 runs (1 discarded
warmup per condition, protocol §5 unchanged; same in-repo transcript
corpus, same pinned server flags, one server live at a time), under
>= 2 conditions:

1. **as-found**: whatever governor/thermal state the session starts
   in, recorded per trial (the harness now ships a per-trial `state`
   record: per-CPU MHz, k10temp Tctl, governor).
2. **contrast: governor pinned to `performance`** (all CPUs, via
   `sudo cpupower frequency-set -g performance`, verified by re-read
   before the run; restored to `powersave` after).

Why governor pin and not thermal soak: the thermal-soak condition is
not controllable within one session (ambient and package temperature
drift over hours and cannot be pinned, only waited for), whereas the
governor is a software pin — deterministic to set, reversible, and
verifiable; and it is the mechanism the single MHz snapshot points
at. Thermal state is still RECORDED per trial (Tctl) so a
governor-vs-thermal confound is visible in the data rather than
assumed away.

**Pre-stated outcome -> conclusion map (committed before the runs):**

- IF the condition medians (J/doc, as-found vs governor-pinned)
  differ by >= 10% AND wall/doc moves the same direction THEN the
  WO-3 -23% is a characterized machine-state effect: report the
  coefficient (J/doc per governor state) and update the ledger from
  "attribution open" to "machine-state characterized".
- IF the medians differ by < 10% THEN the state hypothesis is
  UNSUPPORTED: attribution stays OPEN (recorded as such), with the
  governor pin ruled out as sole cause and thermal state remaining
  as the named untested candidate.
- Any outcome outside this map (e.g. medians differ >= 10% but wall
  moves oppositely; runs invalid; governor pin unsupported on this
  host) is recorded as an ANOMALY, not reshaped into a conclusion.
  Failures (hwmon missing, governor pin unsupported) are recorded,
  not worked around silently. Both outcomes are first-class; both
  numbers stay recorded per the freeze discipline.
