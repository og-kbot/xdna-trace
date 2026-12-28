# Overhead benchmark results

Latest run (v0.2.0 gate, M-A1 DoD item 5):

- date: 2026-12-05
- kernel: 7.3.6-arch1-2 (amdxdna 0.10.0), trace-cmd 3.4.0
- model: gemma3-1b-FLM via lemond 127.0.0.1:13305 (warm)
- N: 5 off + 5 on, 900 max_tokens, stream, paired alternating
- off: 37.33 ± 0.25 tok/s
- on:  37.19 ± 0.30 tok/s
- delta: +0.38% (threshold 5.0%)
- verdict: **PASS**

Warm decode ran ~37 tok/s (cold-load baseline was ~20 tok/s in
M1-BASELINE-20261204; runs here had the model resident and pinned by
prior activity).

Conclusion: amdxdna tracepoint tracing is effectively free at this
workload — well under the 5% [OPEN-B] threshold. "Production-safe
tracing" claim now rests on a measured number.

Re-run: `sudo .venv/bin/python benchmarks/overhead.py --runs 10`


## Interleaved paired A/B under a real mixed workload (2026-12-08)

Protocol: 3 rounds of alternated untraced/traced runs, p8k prompt +
128-token decode, sidecar wall-clock rates (trace-clock independent),
alternation defeats slow drift (thermal/cache), medians defeat
single-run noise. Same host as above (Ryzen AI 7 350, gemma3-1b-FLM
via lemond).

- untraced: 34.91 / 34.88 / 34.80 tok/s (median 34.88)
- traced:   35.04 / 34.90 / 35.01 tok/s (median 35.01)
- delta: -0.36% (traced marginally FASTER — i.e. noise)

Single-host indication, one machine, one model, n=3 per arm. Together
with the paired bench above: capture overhead is indistinguishable
from zero at these workloads.

## Causality a counter cannot give: FLM prefill chunking (2026-12-09)

A single `record` capture around streaming requests at four prompt
sizes (110 / 1176 / 4753 / 8213 tokens, gemma3-1b-FLM) showed prefill
TTFT stepping 0.58 → 1.25 → 4.18 → 7.12 s — and the trace explains
why: prefill executes in chunks of exactly **208 jobs with an
identical lane mix** (hwctx 14:156, 13:26, 12:26), regardless of how
full the chunk is. 4k and 8k prompts are exact integer multiples
(416, 624 jobs). An nvtop user sees "NPU busy" the whole time; only
the trace answers "why didn't my shorter prompt get faster" — chunk
quantization inside the FLM runtime, invisible to any counter
interface. (Held as internal evidence; not filed upstream — no
actionable surface in the wrapping repo.)

Repro: npu-campaign experiments/tier1/runs/20261209-f2-repro/.

## Sensor spike — gate 1(b/c): QUERY_SENSORS validates (2026-12-10)

Pre-stated criteria (campaign ledger, tasks/doctor); script:
benchmarks/sensor_spike.py. Idle 30 s → gemma3-1b-FLM decode
(256 tok, 36.2 tok/s) → idle 30 s, 2 Hz sampling via the doctor ioctl
probe; RAPL core-domain delta as the fabrication check (package-0
exposes no energy_uj on this machine).

| Phase | Median power | IQR |
|---|---|---|
| idle-1 | 273 mW | 273–274 mW |
| decode | **1980 mW** | sampled during active generation |
| idle-2 | 324 mW | 313–339 mW (warm decay tail) |

- P1 decode > idle, outside noise: **PASS** (7.2×; idle IQR ±1 mW)
- P2 return-to-idle within 20% of baseline: **PASS** (+18.7%, decay visible)
- P3 RAPL directional agreement: **PASS** (+1270 J core over the window)

Verdict: **PASS — power/clock overlay greenlit.** Clocks ride the same
ioctl (MP-NPU 1267 MHz / H 1810 MHz, constant across phases).
Derived first-cut energy figure: ~55 mJ/token at 36 tok/s (1.98 W ×
7.1 s / 256 tok) — single run, non-streaming, caveated; the benchmark
matrix (harness v2) is where this becomes a proper column.

Honest caveats: decode-phase sampling was incidental (client timeout
while server kept generating — the number is real mid-decode power but
the harness was accidental; the overlay's sampler replaces it).
Return-to-idle residual +19% suggests a thermal/utilization decay
worth measuring in harness v2. Column utilization stayed 0% peak —
plausible for a 1B model on this array, but the busy% overlay should
validate against a batched workload before being trusted.

## Overlay first live run (2026-12-10, v0.6.0 work @ 7577fec)

`record -o demo -- curl …gemma3-1b-FLM… 128 tok`: sidecar written with
18/18 samples over the 3.6 s window, zero errors; header carries the
final clock dict verbatim (drift 288.5 ms included). Power during
capture: 308 mW idle → median 1656 → max 1943 mW during decode —
consistent with the spike's 1980 mW.

Finding (expected behavior, now confirmed live): **per-job energy is
omitted at 250 ms sampling** — median job window is 7.25 ms, so
windows contain <2 samples and the integrator refuses (by design).
Request-level integration works (~10 samples/2.5 s span). Implication
for harness v2: job-level energy needs adaptive/denser sampling (or
request-level integration only, which is the figure that matters for
energy-per-token anyway). Recorded as a design constraint, not a bug.

## Matrix pass 1 — five-number protocol (2026-12-10, @ aa591ff + fixes)

18/18 runs ok (2 models x 3 classes x 3 runs, harness v2/bench_matrix,
journald telemetry, request-level integration). Medians ±IQR.
**Energy boundary: return-to-baseline (frozen per PROTOCOL.md rule;
both boundaries reported below).**

| cell | TTFT ms | tok/s | p50 ms | mJ/tok (a→b) | decode mW |
|---|---|---|---|---|---|
| gemma3-1b/long-decode | 489 ±10 | 39.3 ±1.0 | 16.1 ±0.3 | 47.9 → 53.8 | 1938 ±57 |
| gemma3-1b/prefill-heavy | 544 ±9 | 40.1 ±0.2 | 4.8 ±0.0 | 32.2 → 76.5 | 1231 ±14 |
| gemma3-1b/short-decode | 487 ±15 | 40.3 ±0.4 | 7.3 ±0.1 | 42.4 → 69.5 | 1700 ±44 |
| qwen3-4b/long-decode | 983 ±10 | 15.4 ±0.2 | 35.9 ±0.6 | 82.7 → 103.4 | 1264 ±31 |
| qwen3-4b/prefill-heavy | 1003 ±24 | 16.1 ±0.5 | 3.1 ±0.0 | 80.7 → 116.4 | 1182 ±27 |
| qwen3-4b/short-decode | 1002 ±5 | 15.4 ±0.3 | 6.0 ±0.1 | 82.6 → 104.8 | 1243 ±19 |

(b) columns are (a) with the frozen-boundary per-cell medians applied.

Findings (pre-stated criteria evaluated):
1. **Boundary freeze: (b) return-to-baseline.** Δ(b)-(a) >= 12.5% in
   every cell, threshold 5% — the rule fired on its first and only
   possible outcome. Decay tail energy is ~2.8–3.5 J per burst,
   near-constant across request sizes: the ramp-down cost dominates
   short requests (gemma prefill-heavy: +137%).
2. **The 4B model is ~2.4x the energy per token of the 1B** (83–115
   vs 32–76 mJ/tok) at ~2.6x lower throughput — and its decode power
   is LOWER (1182–1264 vs 1231–1938 mW): it spends longer at
   moderate power. Energy-per-token tracks time-at-load, not peak
   power.
3. **TTFT scales with model size, not workload** (487–544 ms for 1B
   across classes; 983–1003 ms for 4B) — prefill cost is model-
   bound; the prefill-heavy class's long prompt costs only ~60 ms
   extra TTFT on gemma3.
4. p50 inter-token is stable and tiny (3–36 ms); the token stream is
   not the latency story — TTFT is.

Caveats: single host, single FLM version (2026.50.7), AC power,
ambient 25C; IQRs over n=3. Tail characterization (decay curve
shape) recorded in the pass dir sidecars; harness v3 could fit
tau but the constant-tail finding above answers the methodology
question.

## busy% gate — honest negative (2026-12-12, pre-registered in PROTOCOL.md)

Criteria (fresh-eyes D3, stated before running): (i) peak column
utilization > 0% for >=2 consecutive samples, (ii) monotonic with
batch size {1, 4, 8}. Script: benchmarks/busy_gate.py; concurrent
streaming requests verified real (127-127 content chunks each, all
[DONE]-terminated).

**Verdict: FAIL — busy% stays OUT of the overlay.**

- Column utilization: 0.0% peak at every batch size, while the same
  samples show power tracking load (1629 -> 1866 -> 1878 mW median).
  The column-utilization field is unpopulated on 17f0 for this
  workload; it is not a sampling artifact (power moved in the same
  reads).

Incidental finding (unplanned but checkable): batch concurrency
buys NOTHING on this stack — wall time scales linearly with batch
(3.8 s -> 16.0 s -> 32.3 s for 1x/4x/8x). flm-server serializes
requests; fleet math must not claim batch-throughput gains, and the
fleet formula's per-task energy needs no batch correction.

## CPU-counter feasibility spike (2026-12-12, pre-spec per review)

- intel_rapl binds on this AMD Zen host: package-0 domain WITH
  energy_uj at /sys/class/powercap/intel-rapl:0 (the gate-1(c) spike
  used only the core sub-domain; package coverage discovered here).
  Granularity 0.134 J/update at ~20 Hz; floor ~2.7 W avg over 5 s
  windows — adequate for kJ-scale task totals at ±10%.
- Idle 3.8 W package; 2/4/8-core bursts 31.8/24.7/24.0 W at 5 s
  windows — non-monotonic (boost vs ~25 W sustained PPT cap);
  protocol requires >=3 trials and windows >= task duration.
- Battery power_now = 0 on AC: discharge method rejected as primary,
  optional cross-check on battery only.
- Core sub-domain reads 0 W idle (below counter resolution) — report
  package as primary, core as reference.

## CPU baseline vs NPU — first measured comparison (2026-12-12, PROTOCOL-COMPARISON.md)

Setup per the approved protocol: llama.cpp 1.1.1-1 (build 1579b02545,
CPU-only build — no GPU devices present), gemma-3-1b-it-Q4_K_M.gguf
(sha256 8ccc5cd1...135), -t 16 --parallel 1 -c 8192 --temp 0.0,
same 10 demo transcripts, 3 trials, package-0 RAPL bracketing,
continuous sampling (see bugs note below). Equivalence gate: batch
output-token sums 1066/1051/1051 vs NPU 1022 → 2.8–4.3% (<10% gate)
→ COMPARABLE.

| trial | batch energy | J/task | mJ/tok | wall/task | note |
|---|---|---|---|---|---|
| 1 | 2189 J | 218.9 | 2054 | 9.9 s | cold-start outlier |
| 2 | 733 J | 73.3 | 697 | 5.2 s | |
| 3 | 606 J | 60.6 | 577 | 4.8 s | |

**CPU median: 73.3 J/task, 697 mJ/tok (IQR across 3 trials).**
NPU (frozen boundary, demo rerun): 4.99 J/task (a) / 7.61 J/task (b),
48.9/74.5 mJ/tok. **NPU advantage: 9.6x per task at the frozen
boundary (b) — the primary claim, per the freeze decision — 14.7x
at the request boundary (a)** — and ~1.8x faster per task (2.9 s vs 5.2 s).

Honest notes: (1) trial 1 is a cold-start outlier (2x wall time) —
the median is robust to it but a future run should discard trial 1
explicitly (warmup trial). (2) Planes are asymmetric per the
protocol: CPU = RAPL package-0 (includes SoC/RAM), NPU = amdxdna
driver power (excludes CPU orchestration) — stated on every
appearance of these numbers. (3) Greedy decoding is deterministic:
trials 2/3 produced IDENTICAL token streams; trial 1 differs
(warmup), consistent with the quant+lazily-initialized graph.

Bring-up: FOUR invalid attempts preceded the valid run above
(enumerated; none recorded as results):
1. crash — multiprocessing worker + stdin heredoc incompatible;
2. fixed 120 s idle tail baked into the batch total (~460 J of idle
   counted as work) and no sample persistence for post-hoc trimming;
3. RAPL counter wrap unhandled on the first bracket after idle
   (one trial read 4.65 MJ for a ~3 kJ batch);
4. sampler restart between phases dropped request-phase samples —
   reported 0.1 W average during active decode (physically
   impossible reading = finding, not noise), plus trimming fired
   mid-batch.
Valid run = the first with a single continuous per-trial sampler,
wrap-aware deltas, and trim only after the request phase. A future
run uses the now-implemented warmup trial 0 (PROTOCOL-COMPARISON.md
§5); the table above predates that rule and stands as recorded
(median of 3, cold-start outlier honestly labeled; recompute without
trial 1 gives 66.9 J/task — the 9.6x headline survives the gap).

## CPU baseline — protocol-compliant rerun (2026-12-12, post-warmup-rule)

Warmup trial 0 run and discarded before measurement (PROTOCOL-
COMPARISON.md §5, implemented). Same pinned setup as the first run.

| trial | batch energy | J/task | mJ/tok | wall/task |
|---|---|---|---|---|
| 1 | 737.6 J | 73.8 | 692 | 5.0 s |
| 2 | 608.0 J | 60.8 | 578 | 4.8 s |
| 3 | 610.7 J | 61.1 | 581 | 4.8 s |

Warmup verdict: it worked — no cold-start outlier (first run's
trial 1 was 2x wall time; here trial 1 sits in-family). Identical
greedy token streams across trials 2-3, as expected.

**CITABLE HEADLINE (supersedes the grandfathered numbers): CPU
median 61.1 J/task, 581 mJ/tok -> NPU advantage 8.0x per task at
the frozen boundary (b), 12.2x at the request boundary (a), ~1.7x
faster per task.** The earlier 9.6x/14.7x figures included a
cold-start outlier in the median and are superseded, not hidden —
both tables stay in this file permanently, per the freeze rule's
"both numbers stay recorded" discipline.

## iGPU baseline — Vulkan column (2026-12-14, PROTOCOL-COMPARISON.md Amendment v0.9.0)

Pre-registered amendment (commit e869df1, written BEFORE measurement):
backend pinned to llama.cpp Vulkan on the Radeon 860M; HIP/ROCm
explicitly out-of-scope. **Plane statement (repeated per protocol):
CPU and iGPU share the SAME measurement plane — RAPL package-0. The
iGPU-vs-CPU delta is iGPU-vs-cores efficiency within one package
budget, not a cross-plane comparison.** The NPU column remains the
asymmetric amdxdna driver plane.

Pins (pre-registered, reproduced here): llama.cpp 1.1.1 build
1579b02545 built from the v1.1.1 source tag with `-DGGML_VULKAN=ON`
(same commit as the CPU pin; only the backend differs — upstream's
v1.1.1 stable release ships no Linux binaries, and the AUR
`llama.cpp-vulkan-stable-bin` conflicts with the pinned CPU-only
`llama-cpp` package, so source build into
`~/labs/projects/llama-vulkan-build` was chosen). RADV/Mesa:
`vulkaninfo --summary` → device `AMD Radeon 860M Graphics (RADV
KRACKAN1)`, driver `radv Mesa 26.3.1-arch1.3`. Server flags:
`--parallel 1 -c 8192 --temp 0.0 -ngl 99 --port 13307`; ggml init log
confirms every layer assigned to `Vulkan0` (KRACKAN1, 0000:c4:00.0).
Model identical to CPU/NPU runs (sha256 8ccc5cd1...135, verified
before launch).

### Attempts (all recorded; invalid runs are data)

- **Attempt 1 — INVALID (environment)**: full run aborted —
  `/sys/class/powercap/intel-rapl:0/energy_uj` returned EACCES (0400
  root-only). No samples collected; trial 0 warmup only. Fixed with
  `sudo chmod a+r` on the two energy_uj files + max_energy_range_uj
  (visible act; the REPRO-CPU guide never documented how the Dec-12
  CPU run obtained read access — gap noted).
- Smoke (1 warmup + manual probes): decode 43 tok/s, TTFT 0.04 s, all
  layers on Vulkan0 → **no ggml-vulkan CPU fallback**. End-to-end
  2.10 s/request vs CPU's recorded ~2.76 s/request → ~24% faster.
  NOTE: the brief's smoke reference "~217 tok/task" is inconsistent
  with the recorded CPU artifacts (1051 tokens / 10 tasks ≈ 105
  tok/task; the 4.8 s wall/task includes the harness's 2 s
  inter-request gaps). Against the actual artifacts the smoke gate
  PASSES; against the brief's literal figure (45 tok/s) it would be
  marginal. Recorded both; proceeded on the artifact-based verdict.

### Measured run (attempt 2 — VALID): warmup trial 0 discarded, 3 trials

| trial | batch energy | J/task | mJ/tok | wall/task | tok sum |
|---|---|---|---|---|---|
| 1 | 958.0 J | 95.8 | 900 | 4.54 s | 1064 |
| 2 | 953.3 J | 95.3 | 892 | 4.54 s | 1069 |
| 3 | 889.0 J | 88.9 | 834 | 4.44 s | 1066 |

**iGPU median: 95.3 J/task (IQR 88.9–95.8), 892 mJ/tok (IQR
834–900), wall/task 4.54 s (IQR 4.44–4.54).**

Equivalence gate: token sums +1.2%/+1.7%/+1.4% vs the CPU run's 1051
— well within ±10% → COMPARABLE. Greedy numerics differ slightly
across backends as pre-registered; delta reported above.

**HONEST HEADLINE: within the shared package-0 plane, the Radeon 860M
iGPU is only ~5% faster per task than the CPU cores (4.54 s vs 4.76 s)
and costs ~56% MORE package energy (95.3 vs 61.1 J/task median, 892 vs
581 mJ/tok). Routing this workload to the iGPU buys almost no wall
time and a package-energy penalty; the NPU column (4.99 J/task
request-level (a); 7.61 J/task at the frozen boundary (b); amdxdna
plane — asymmetric) remains the only offload
that actually saves energy on this host.** Vulkan IS viable on this
stack (no fallback, equivalence gate passed) — it just does not win
the efficiency comparison at ±10% precision.

## Embeddings column (WO-3, 2026-12-13) — PROTOCOL-COMPARISON.md Amendment v0.9.1

> **WO-2 erratum (2026-12-13):** the CPU cell below was later
> reproduced at −23% (fresh-eyes, 26.0 J/doc) and a
> pre-registered governor-pinned contrast (Amendment v0.10.0) did
> NOT support the frequency-state attribution (1.6% median delta
> < 10% threshold). The recorded 33.6 J/doc median stands per the
> freeze discipline; attribution remains OPEN — see the ledger
> below for the full erratum.

Pre-registration commit 5e9bc2f (BEFORE measurement). Harness
`benchmarks/embed_baseline.py`, raw artifacts `runs/embed-2026-12-13/`
(gitignored). Corpus: the exact 10 demo transcripts (unmodified);
model pins repeated here per the amendment: NPU = FLM
`embed-gemma:300m` (quant unknown); CPU/iGPU =
`embeddinggemma-300M-Q8_0.gguf` sha256 `b5ce9d77…90d63`, llama.cpp
1.1.1-dev build 12977 (1579b02545), flags `-c 2048 -b 2048 -ub 2048
--parallel 1 --embeddings` (+`-ngl 99` iGPU). Equivalence gate
(pre-registered): mean cosine ≥ 0.99 vs CPU reference. Planes: NPU =
amdxdna driver (asymmetric); CPU/iGPU = RAPL package-0 (shared).

Invalid runs recorded, not retried into compliance:

- NPU first run: harness bug (doc indices sent as `input` items) →
  10×400, recorded as INVALID (`embed-npu.invalid-energy-units.json`
  also captures an earlier 1000× energy-unit bug run — both kept).
- Fixed harness; all 27 measured trials below are from the valid runs.
- One leftover llama-server (an untracked `/tmp/igpu-repro` chat
  server on 13307) was found running at session start and was stopped
  before measurement (background-load discipline); it belonged to a
  merged repro, not to this branch.

Cosine spot-check (10 docs, gate 0.99):

- iGPU vs CPU: mean 0.99955 (per-doc 0.9993–0.9997) → **PASS**
  (identical GGUF; residual = backend numerics only) → COMPARABLE.
- NPU vs CPU: mean 0.97457 (per-doc 0.9712–0.9783) → **FAIL** of the
  pre-registered gate. Tightly clustered ~0.975, dim 768 — consistent
  with FLM's undisclosed quantization/prompt handling differing from
  Q8_0, not with a wrong model. **NPU figures below are reported but
  equivalence is NOT demonstrated cross-quant**; the cross-plane
  headline carries that flag.

### Results — mJ/doc and docs/sec (median + IQR, n=3, warmup discarded)

| backend | batch | mJ/doc | docs/s | plane |
|---|---|---|---|---|
| NPU (FLM) | 1 | 654.8 (652.7–659.2) | 1.04 (1.03–1.04) | amdxdna ⚠ not equivalence-gated |
| NPU (FLM) | 4 | 601.1 (593.8–603.8) | 1.35 (1.33–1.37) | amdxdna ⚠ |
| NPU (FLM) | 8 | 595.9 (557.6–1005.3)* | 1.39 (1.35–1.43) | amdxdna ⚠ |
| CPU | 1 | 33636 (33223–34130) | 1.10 (1.10–1.11) | RAPL package-0 |
| CPU | 4 | 33049 (33014–33582) | 1.08 (1.08–1.10) | RAPL package-0 |
| CPU | 8 | 33302 (31239–35002) | 1.08 (1.08–1.09) | RAPL package-0 |
| iGPU (Vulkan) | 1 | 12706 (12343–15237) | 3.23 (3.03–3.57) | RAPL package-0 |
| iGPU (Vulkan) | 4 | 12701 (12378–13178) | 3.03 (2.94–3.23) | RAPL package-0 |
| iGPU (Vulkan) | 8 | 11743 (11455–12004) | 3.23 (3.23–3.45) | RAPL package-0 |

\* batch-8 NPU trial 3 = 10053 mJ vs 5576/5959 for trials 1–2 —
recorded as measured (no post-hoc rejection); median absorbs it, the
IQR reflects it.

### Serialization re-check (pre-registered in Amendment v0.9.1)

**Verdict: CONFIRMS the summarization-class finding** — concurrent
requests serialize on FLM; no batch correction belongs in the fleet
formula. Evidence: NPU batch-1 (10 concurrent 1-doc requests) wall
9.6 s ≈ 10× the single-request latency; throughput moves 1.04 → 1.39
docs/s for 8× batch, far below linear. The in-request batching the
endpoint adds is worth only +34% docs/s (a partial effect the chat
class lacks — noted, not a refutation). CPU/iGPU are pinned
`--parallel 1` and are flat by construction.

### Honest headline

- Within the shared package-0 plane: iGPU beats CPU 2.6× on energy
  per doc (12.7 vs 33.6 J/doc) and ~3× on docs/sec — for embeddings,
  unlike the summarization class, Vulkan offload IS the efficiency
  move inside the package budget.
- Cross-plane (⚠ asymmetric, NPU equivalence gate FAILED at 0.9746):
  FLM reports ~19–21× less energy per doc than iGPU package-0 and
  ~51× less than CPU. Direction is credible; magnitude is NOT
  commensurable and must not enter the fleet formula as-is.
- Batch scaling buys nothing on any backend (CPU/iGPU flat by pin;
  NPU +34% max) — pre-registered serialization verdict CONFIRMS.

## Workload × backend matrix (WO-4, 2026-12-14) — all numbers copied
## verbatim from the sections above; no re-derivation, no new runs

Medians (IQR) over the valid measured runs of each section: n=3
trials per summarization cell, n=3 per embeddings cell (batch-1 row,
the fleet-formula row). Every cell carries its plane; the NPU plane
is asymmetric on both workloads.

### Summarization (decode-bound; 10 transcripts, gemma3-1b)

| backend | J/task | mJ/tok | wall/task | plane |
|---|---|---|---|---|
| CPU (llama.cpp) | **61.1** (60.8–73.8) | 581 | 4.8 s | RAPL package-0 |
| iGPU (Vulkan, Radeon 860M) | 95.3 (88.9–95.8) | 892 | 4.54 s | RAPL package-0 (shared with CPU) |
| NPU (FLM) | **7.61** at frozen boundary (b); 4.99 request-level (a) | 74.5 (b) / 48.9 (a) | 2.9 s | amdxdna driver ⚠ asymmetric |

NPU is **8.0× less energy than CPU and 12.5× less than iGPU** at the
frozen boundary; within the shared package-0 plane the iGPU costs
~56% MORE energy than plain CPU for ~5% less wall time. Planes
asymmetric for the NPU row: the true system ratio lies between the
(a) and (b) ratios.

### Embeddings / indexing (prefill-bound; 10 transcripts, batch 1)

| backend | J/doc | docs/s | plane |
|---|---|---|---|
| CPU (llama.cpp) | 33.6 (33.2–34.1) | 1.10 | RAPL package-0 |
| iGPU (Vulkan, Radeon 860M) | **12.7** (12.3–15.2) | 3.23 | RAPL package-0 (shared with CPU) |
| NPU (FLM) | 0.655 (0.653–0.659) ⚠ **equivalence gate FAIL** | 1.04 | amdxdna driver ⚠ asymmetric, not equivalence-gated |

The NPU column's ⚠ is not a footnote: the pre-registered cosine gate
FAILED cross-quant (0.9746 < 0.99), so the NPU embeddings figure is
direction-credible, magnitude-INCOMMENSURABLE (FLM quant undisclosed)
and must not enter the fleet formula as-is. Within the shared plane,
the iGPU is 2.6× less energy per doc than CPU and ~3× faster — the only
workload where the iGPU pays. FLM serialization CONFIRMED across
both classes (no batch correction in fleet formulas; summarization
finding re-confirmed on embeddings by Amendment v0.9.1).

### Routing verdict — which backend for workload X

- **Summarization (decode-bound): NPU.** 8.0× less energy than CPU,
  12.5× less than iGPU, ~1.7× faster. iGPU saves nothing over plain
  CPU on energy and is a slight penalty.
- **Embeddings/indexing (prefill-bound): iGPU first.** 2.6× less
  energy than CPU, ~3× faster — the only workload where the iGPU
  pays. NPU is cheaper still, but only if the equivalence caveat
  (cosine FAIL cross-quant) is accepted for the use case.
- **Generalizing (one host, one model per class):**
  on this APU, decode-bound LLM inference gains nothing from the iGPU
  (shared DDR5 — no bandwidth advantage over the CPU cores);
  compute-bound prefill does. Planes are asymmetric for the NPU
  column — stated once more here, stated on every row above.

### Fleet math (frozen boundary; parametric, labeled placeholders)

- Summarization: ~(61.1 − 7.6) J × 100 tasks/day ≈ **5.4 kJ/day/seat**
  (frozen boundary, per the fleet formula in the campaign evidence
  pack).
- Embeddings per 1k docs: CPU **33.6 kJ**; iGPU 12.7 kJ; NPU ~0.65 kJ
  IF the equivalence caveat is accepted — direction-credible,
  magnitude-incommensurable (FLM quant undisclosed); say exactly
  that, do not put the NPU figure in a fleet formula.

### Reproducibility ledger — both outcomes recorded

- **WO-1 iGPU cell: reproduced twice independently — PASS.**
  Single-trial fresh-eyes runs measured 95.3 J and 98.0 J per batch
  against the recorded 95.3 J median; pre-stated pass window
  [80, 105] J → both runs inside (95.3 exact, 98.0 near the top).
  Identical
  greedy token streams across reproductions.
- **WO-3 embeddings CPU cell: reproduced at −23% — PASS-window FAIL,
  recorded as such.** Fresh-eyes rerun: median 26.0 J/doc
  (26073/25997/25682 mJ/doc — tight IQR) vs the recorded 33.6 J/doc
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

## Prefill prompt-length ramp (gemma3-1b-FLM, 2026-12-13) — characterization

Not part of the matrix; a prompt-length characterization on the
summarization model. Measured after the matrix work; recorded here
because it bears on routing short-segment workloads.

Prefill efficiency (telemetry `prefill_speed_tps`, streamed chat
requests, 32 completion tokens each):

| Prompt tokens | n | Prefill tok/s (range) |
|---|---|---|
| 109 | 3 | 202-207 |
| 259 | 3 | 367-377 |
| 609 | 1 | 667 |

TTFT rises 0.55 -> 0.72 s across the first two cells; the job
stream is invariant (302 `NPU job` events at both 109 and 609
prompt tokens, and at 259; event totals 3,635-3,643), while total
job busy time grows (1.66 s at 109 tokens, 1.76 s at 259, 1.87 s
at 609). The dispatch structure is fixed; per-job work scales with
prompt length. This disproves the pad-to-256-multiple floor
hypothesis the measurement was designed to test (`L_MIN = 256`
in FLM source is present but its runtime effect at these sizes is
not a job-count change; the tested floor mechanism is unsupported,
cause OPEN). Short prompts pay a 2-3x per-token prefill penalty
relative to ~600-token prompts on this host.

Caveats: single host, one model, window-level; the 609-token cell
is n=1. A 1,009-token measurement was attempted but its result was
not retained in artifacts and is not recorded here. Raw artifacts:
npu-campaign `tasks/prefill-quantum/` (exp1, exp2-n100/n250,
exp3-n600).

Upstream verdict: characterized, not filed. Below the contribution
threshold for a performance observation with no identified defect:
no fix recommendation is possible without the mechanism, and the
affected absolute energies are small. The routing caveat below is
the retained output.

## E4 phase decomposition + decode-speed root cause (2026-12-20; stage-5 correction 2026-12-20)

Spec: `docs/DESIGN.md §E4` (Goal 3 capability serving Goal 1 routing;
through-line: counters cannot distinguish H1 weight-streaming from
H2 firmware pacing — E4 decomposes per-token cycles so the upstream
venue can be chosen by data). Stages 1–2 + scaling subset executed;
stage 5 (independent review) in progress: the reviewer found two
defects — a factual error in the speed root cause (fixed below: the
Dec 19 slowdown was concurrency on the serialized flm-server, not
prompt length) and a `cycle_ms` bug that diluted `bracket_share_pct`
across inter-request idle gaps (fixed: cycle time is now the sum of
per-request decode spans; a regression fixture pins it). Both
captures were re-run after the fix; the numbers below are the
corrected outputs. Artifacts operator-local (mail-agent state dir,
never committed here — aggregate numbers only): captures
`e4capture3` (qwen3.5-4b-FLM, 30 sanitized bounded-proton texts) and
`e4gemma` (gemma3-1b-FLM, first-5 subset), correlated +
token-injected copies, `report --phases --json` output. The replay
drive scripts are operator-local in that state dir, NOT this repo's
`scripts/`. Token counts are SSE delta-chunk counts (1 chunk/token
proxy on FLM) because this lemond build's journal lines carry no
token counts — method recorded in artifacts.

### Q1/Q2 — where decode time goes (pre-registered rule, unchanged)

Post-fix values (`cycle_ms` = sum of per-request decode spans):

| Model | Decode jobs | Jobs/tok | Pos medians (ms) | Shares % | Dominance | FW bracket |
|---|---|---|---|---|---|---|
| qwen3.5-4b (30 req) | 11,802 | 3.35 | 9.28 / 41.19 / 57.12 | 8.7 / 38.3 / 53.0 | **position-2** | 9.26 ms, 12.0% |
| gemma3-1b (5 req) | 1,904 | 3.40 | 17.40 / 18.62 / 7.26 | 40.2 / 43.0 / 16.8 | uniform | 7.24 ms, 23.4% |

Dominance verdicts are UNCHANGED by the correction (position-2 and
uniform as first recorded); only the firmware bracket share moved
(qwen 10.0% → 12.0%, gemma 14.5% → 23.4%) because inter-request
idle no longer inflates the cycle denominator. Gemma at 23.4% is
still well below the pre-registered H2 bar (50% share, or bracket
median >= position median 17.40 ms — 7.24 < 17.40), so the verdicts
stand.

Firmware ambiguous pairings, both bases stated: the pairing rule is
temporal-nearest on channel, and a set_tail→rx pair counts as
ambiguous when more than one set_tail was pending on the channel.
qwen: 3,930 of 13,650 paired brackets ambiguous (17,580 mailbox
set_tail submissions (uncollapsed; 4x fewer than raw mbox events). gemma: 635 of 2,315 paired brackets
ambiguous (2,950 set_tail submissions, uncollapsed). Ambiguity would withhold an H2
verdict; it does not affect the H1 branch. Prefill excluded by the
documented lane/cadence gates (spec); mode ordinal-mod.

### Q3 — scaling + bytes/token denominator (closed 2026-12-20)

Dominant-position duration falls 57.12 ms (4B) -> ~18.6 ms (1B),
~3.1x for ~4x parameters — direction supports H1. Verdicts differ
by rule application (qwen position-2 vs gemma uniform: two heavy
positions, none >= 50%); routing conclusion still withheld below.

Blob weights located in the FLM model store (operator-local;
paths/sizes only recorded here): qwen3.5-4B text `model.q4nx`
2,750,560,152 B (+ vision 667,061,544 B; dir 3.18 GiB — matches
the Lemonade API `size: 3.2` field, GiB on disk), gemma3-1b
`model.q4nx` 1,229,131,768 B (1.14 GiB; API `size: 1.2`).
Effective streamed bandwidth, text weights once per token over
the position-median cycle (ESTIMATE — assumes full weight stream
per token, excludes KV/dequant copies): qwen 2.75 GB / 107.6 ms =
**25.6 GB/s**; gemma 1.23 GB / 43.3 ms = **28.4 GB/s**. Both models
land at the same effective bandwidth — the shared-ceiling signature
of #629 Hypothesis B (~23 GB/s there vs ~47 GB/s official), and
inconsistent with Hypothesis A fixed host cost. If only the
dominant qwen position streams the weights, its rate is 48 GB/s
(official-class) — which species streams what is NOT established.
Host differs from #629 (11 GiB, speed unverified here, vs their
2x32 GB DDR5-5600 at bus ceiling): comparison is directional.

### Speed root cause: Dec 19 ~38 s/item vs Dec 20 ~11 s/item

Stage-5 correction: the first record attributed the slowdown to
prompt length. That was wrong. Reviewer-verified from capture
timestamps (facts restated, not re-derived from mail content):

- The Dec 19 run overlapped a concurrent bounded-chunk1 drive on
  the SAME serialized flm-server (06:15–06:37). During the overlap,
  tuned messages took 47.5–59.1 s/msg — two drives queueing on one
  server.
- After chunk1 finished (06:37:26), tuned outputs #16–27 and #29–30
  ran SOLO at 10.6–12.2 s/msg at 585–586 jobs/msg — today's shape,
  and within noise of the Dec 20 tuned figure. Same prompt-length
  regime, ~5x faster per message: prompt length is ruled out as the
  primary cause.
- 3,807 extra jobs ran in the 06:40:02→06:44:14 gap (chunk1 tail
  draining after the tuned stream's last message) — the concurrent
  run's residue, consistent with shared-server queueing.
- The 24k→8k-char and 512→128 max_tokens tuning is correctly
  attributed to an EARLIER sample, not this run: the drive.py
  comment that first recorded the prompt-length hypothesis refers
  to a previous capture, and the tuned parameters predate the Dec 19
  run. Prompt length is a property of the workload, not the cause
  of the Dec 19 vs Dec 20 difference.

**Root cause: concurrent drive runs queueing on the serialized
flm-server.** The host runs one server; two concurrent drives
interleave requests and each pays the other's queue time.

Induction (A/B on a 5-msg subset, operator-run 2026-12-20), scope
stated honestly — NOT reproduced under memory pressure:

| Condition | s/item | Swap used |
|---|---|---|
| Baseline | ~11.3 | 27 MiB |
| +gemma loaded, +5 GiB hog (avail 7.0->0.6 GiB) | ~11.3 (no change) | 2.4 GiB |
| +16 CPU-saturating threads | ~17 (~1.5x) | — |

Memory/swap pressure excluded on this evidence (no degradation with
+5 GiB anonymous hog / 2.4 GiB zram swap; single 5-msg subset, one
operator run — not an independent reproduction). CPU contention
degrades throughput ~1.5x, secondary to the concurrency effect
(which produced ~5x). Streaming excluded (non-streaming capture
also ~11 s/item). 700-mail projection restated on SOLO-tail
numbers: 700 x 10.6–12.2 s ≈ 2.1–2.4 h; the earlier ~2.1 h figure
was right by luck (it used the tuned shape, not the overlapped
47–59 s/msg shape, which would project ~10–12 h under concurrency).
Serialization (no batch correction) remains the operative fleet
assumption, unchanged from the main matrix.

### Quality proxy (gemma vs qwen, same 5 prompts)

Output lengths comparable (373-574 vs 437-536 chars); word-overlap
(Jaccard) 0.14-0.45 — free-form paraphrase makes this a weak proxy,
NOT a classifier-quality verdict. Quality gate remains operator
adjudication or constrained-label classification on the full set.
Operator adjudication (2026-12-21): gemma3-1b is a no-go for the
classifier task (not smart enough); recorded in mail-agent
DOCTRINE.md. The 1b-vs-4b scaling data above stands as perf
characterization only.

### Upstream verdict

Not filed. E4 capability + Goal-2 reference numbers recorded;
Goal-1 routing: denominator closed above (estimate-labeled);
full-set gemma
run if pursued, and stage-5 re-review of this corrected record.
Repro: the replay drive scripts are operator-local (mail-agent
state dir, not this repo's `scripts/`); analysis is
`xdna-trace report --phases --correlated`. Caveats: single host
(11 GiB, zram swap), kernel 7.3.9, heuristic prefill exclusion,
chunk-proxy token counts.

### Source spike (FastFlowLM main, shallow clone 2026-12-20)

FLM backend is fully MIT-open (dev-kit open-sourced 2026-12-04):
engines in `flm-dev-kit/FLM_DLL/detail/`, kernels in
`FLM_Xclbin/`, assignment in `kernel_assignment.md`. Installed
runtime here is FLM v1.0.15 / XRT 2.25.00 (main-vs-release skew
noted; structure below is main).

Decode findings [SOURCE-VERIFIED, `gemma_text_npu.cpp` forward(),
`qwen3_5vl_npu.cpp` forward()]:
- Both models decode as: embedding -> ONE fused `layers_run`
  runlist (all layers, single submission when preemption off) ->
  separate lm_head (qwen shares the layer hwctx via
  `qwen3_5_decode.switches` when present). Matches `decode.layer`
  hook design in #743.
- **No per-token dequantisation staging in decode.** Gemma's
  separate `dequant.xclbin` apps run only in prefill (per layer
  per chunk into bf16 BOs, reused across chunk tokens); qwen
  prefill fuses dequant into `dequant_mm` kernels. Decode layer
  kernels receive packed `proj_weights` directly.
- ~3.35 jobs/token in traces vs ~3 host submissions (embed,
  layers_run, lm_head): consistent in count; exact runlist ->
  fence/job mapping is driver-internal [NOT PROVEN from source].

Consequence for #629: Hypothesis B's "second full read" variant
(dequant staging per token) is eliminated for decode by source;
remaining B mechanism is the single weight stream itself at
~26-28 GB/s effective. Maintainer questions narrow to: expected
runlist->job mapping, and whether Linux DMA/BO path for the
layer kernel is expected to beat that rate.

## Bound classification: two-model DRAM scaling (2026-12-27)

Method: xdna-trace record (tracepoint capture) + `--model-meta` bound
classification (docs/DESIGN.md §CAND2, amendment v1.2 telemetry-first
T_token). Floor = model.q4nx blob bytes / 50 GB/s effective DRAM BW
(LITERATURE [2] §5.2.1, same SoC). R_agg = decode time per token (FLM
usage `decoding_duration`, server-authoritative) / floor.
Pre-registered bands: H1 (DRAM-bound) R ∈ [1.0, 1.5]; H3 R > 2.
Prompt identical across trials; 128 max_tokens; single request per
capture; clocks from sidecar (qwen 1267 MHz, gemma 1106 MHz p50).

| model | blob | floor/tok | R per trial | median | verdict |
|---|---|---|---|---|---|
| qwen3.5-4b (hybrid lin+full attn) | 2.75 GB | 54.9 ms | 1.27 / 1.18 / 1.19 | 1.19 | H1 |
| gemma3-1b (plain GEMM) | 1.23 GB | 24.6 ms | 1.01 / 1.10 / 0.99 | 1.01 | H1 |

Findings:

- **Decode is DRAM weight-streaming-bound on both models**: measured
  tok/s tracks blob size linearly (qwen 15.3 tok/s, gemma 40.4 tok/s;
  blob ratio 2.24, tok/s ratio 2.64 — residual explained by clock
  difference 1267 vs 1106 MHz). Planning rule for FLM-served decode on
  Ryzen AI 350: tok/s ~= 50 GB/s / model bytes, within ~25%.
- Headroom above the wall: 19–27% (qwen) and ~1–10% (gemma) — i.e. the
  FLM runtime is near-optimal for decode; the levers are model size and
  quantization, not runtime fixes.
- Caveats: n=3 trials, one host, one prompt, two SKUs' worth of one SoC
  family (Ryzen AI 7 350); BW basis ±20–30% (gemma trial 3 reads 0.99,
  at the floor edge — consistent with the BW basis being conservative
  rather than the model being super-linear); q4nx internal layout
  undocumented (floor uses measured blob bytes; container overhead
  included); gemma blob/param ratio 1.23 B/param vs qwen 0.667 suggests
  bf16-stored embedding (unverified).
- Anomaly note: an earlier capture pair showed a 3x jobs/token swing;
  root-caused to span bookkeeping (idle keepalive tail + no-pid-filter
  join), not hardware — see docs/BACKLOG.md. Telemetry-first T_token
  (amendment v1.2) exists precisely to prevent this class of error.
