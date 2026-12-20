# Spark test — arm B (frontier tier): strategist answer

*Answering `docs/SPARK-PROMPT.md` §3 against `docs/SPARK-PACKET.md`.
Every claim is trace-backed to the packet with a section anchor, or labeled
**[HYPOTHESIS]**. PUBLIC/SYNTHETIC context only. The bandwidth/memory ceiling
is treated as established physics: no host-side decode optimization is proposed
anywhere below. I have read arm A (worker tier) and its grade card; where I
agree with arm A I say so and go one level more specific, per the grading bar
(exact byte math; exact tracepoint names).*

*Scope note: the packet as built (`docs/SPARK-PACKET.md`, ~4914 lines) does not
contain: the FLM quantization format, any model weight-byte footprint, hidden
dimensions / layer counts / KV precision, the Strix Point memory-subsystem
ceiling, or NPU/memory clock records for the decode runs. §1.3 lists each
missing number and exactly how to obtain it. Nothing below invents them.*

---

## 1. Experiment design: prove or refute the ~50 GB/s weight-stream estimate

### 1.1 What the packet actually contains (and what it does not)

The estimate is stated twice with identical scope: qwen3.5-4b decode at
14.3–14.8 tok/s, 3.03 jobs/token, lanes ~96% occupied, no dispatch gaps,
~1.38 W, "~50 GB/s effective weight-stream estimate, LABELED estimate not
proven," attached to upstream issue #629 Hypothesis B (mail-agent BACKLOG
performance section; restated in VISION "Current lead candidate"). I agree
with arm A's first finding: **the derivation arithmetic is not in the packet** —
no bytes-per-token figure, no weight footprint, no bandwidth denominator. An
estimate without a written derivation cannot be refuted; it can only be replaced
by a table. The experiment's first deliverable is therefore the derivation
itself, written down before any new run.

The one hard identity the whole design rests on:

> effective bandwidth (GB/s) = (bytes moved per token) ÷ (seconds per token)

At 14.5 tok/s, ~50 GB/s implies ~3.4 GB moved per token
(50 ÷ 14.5 ≈ 3.45 GB). That is the number to decompose: weight bytes +
KV bytes + overhead, each measured or bounded independently. Everything below
is a machine for producing the two sides of that division from independent
channels so they can disagree with each other — disagreement is the falsifier.

### 1.2 The design: two-axis sweep + per-job phase split, pre-registered

Methodology is owned already: PROTOCOL standard ("pre-stated criteria, paired
runs, reproducible harnesses," VISION §Why; Amendment v0.10.0's
outcome→conclusion map is the template). Reuse it exactly, including per-trial
state capture and the power sidecar.

**Axis 1 — weight footprint (primary).** Decode a fixed token budget across
models differing primarily in weight bytes while holding architecture class
constant: gemma3-1b-FLM (already measured: 39.3 ± 1.0 tok/s long-decode,
RESULTS matrix), qwen3-4b (15.4 ± 0.2 tok/s, same matrix), plus — if the
runtime allows — a second quantization of one same model (same weights,
different bytes/param). Record per trial: tok/s from the usage chunk
(authoritative counts), jobs/token, per-job p50, lanes, power sidecar, NPU
clock and governor/thermal state (harness already ships this per v0.10.0).

Note the packet already contains a first, unregistered datapoint on this axis:
39.3/15.4 ≈ 2.55× tok/s ratio for 1B→4B. **[HYPOTHESIS]** if both are the same
quant family this is already suggestive of weight-proportional scaling — but it
is *not* evidence yet, because the quant formats are undisclosed (see §1.3),
the runs were not paired, and no outcome map was pre-registered. The experiment
turns this suggestive ratio into a falsifiable one.

- **Bandwidth-bound prediction:** tok/s ∝ 1/(bytes per token). Per-job p50
  scales the same way; jobs/token stays ~constant (the prefill ramp showed the
  job *stream* is fixed at 208-job chunks with identical lane mix hwctx
  14:156, 13:26, 12:26 while per-job work scales — packet §"Prefill
  prompt-length ramp"). Dispatch structure invariant, per-job duration scaling:
  that is the bandwidth signature.
- **Falsifier 1a:** tok/s invariant (or weakly varying) across a ≥2× change in
  weight bytes with jobs/token constant. If a 4B token costs the same wall time
  as a 1B token, time is not spent streaming weights — Hypothesis B is dead and
  the bound is compute- or firmware-side.
- **Falsifier 1b:** tok/s tracks the NPU *compute* clock while the memory clock
  is pinned. Bandwidth scales with the memory clock; throughput following a
  clock the bus does not follow excludes a bandwidth ceiling. Requires the
  per-trial clock record; without it this confound stands (the repo's own
  v0.10.0 history — CPU-side −23% discrepancy, attribution OPEN on
  governor/thermal — demands this be named, and the 14.3–14.8 tok/s decode
  range currently carries no clock record).

**Axis 2 — context length (KV-traffic probe).** Fixed token count at short vs
long context (e.g. 200 vs 4000 cached tokens). Weights/token constant;
KV-bytes/token grows with context.

- **Bandwidth-bound prediction:** per-token time grows with context by roughly
  the KV-read share of total traffic. The *slope* estimates the KV fraction
  and, by subtraction against Axis 1, pins the weight share by a second
  independent route. Two routes to the same constant.
- **Falsifier 2:** per-token time flat across a large context range ⇒ KV is not
  re-read per token in the assumed way, contradicting Hypothesis B's mechanism
  even if the headline 50 GB/s number happens to hold.

**Corroborating channel — power.** ~1.38 W during the qwen decode (BACKLOG);
power already proved the one trustworthy sensor on this host when the
utilization counter lied (busy% gate: column utilization 0.0% peak at every
batch size while power moved 1629→1878 mW — "the driver's utilization field is
unpopulated on 17f0"). **[HYPOTHESIS]** a memory-bound loop is power-flat and
clock-insensitive relative to a compute-bound one; use power as the independent
witness for both axes.

**Pre-registered outcome map (committed before any run):**

- IF tok/s scales as 1/(bytes/token) within noise on Axis 1 AND grows with
  context on Axis 2 with a mutually consistent KV share, THEN Hypothesis B is
  proven to within a stated efficiency factor: publish the derived GB/s with
  derivation, uncertainty, and n, and hand upstream the batching/spec-decode
  case as a table, not an estimate.
- IF either falsifier fires, THEN Hypothesis B is refuted; the packet's
  "attribution OPEN" discipline applies (v0.10.0 precedent): record what the
  data supports, name the next mechanism, do not reshape the outcome.
- Anything in between is an anomaly with raw artifacts attached, per PROTOCOL.

### 1.3 The byte-math ledger: what is missing and exactly how to get it

To beat an estimate into a derivation, each of these must be filled in. The
packet contains none of them; each line states the source, not a guess:

1. **Weight bytes per model (the numerator's largest term).** Packet status:
   FLM quantization explicitly undisclosed ("FLM quant undisclosed,"
   "magnitude-incommensurable," RESULTS embeddings + ROUTING sections); CPU
   baseline used gemma-3-1b-it-Q4_K_M.gguf but that quant is the llama.cpp
   file's, not FLM's. How to obtain: weigh the actual artifact the NPU
   executes — size the FLM model blobs/cache on disk for gemma3-1b-FLM and
   qwen3.5-4b, and read the quant/format from the runtime's model manifest or
   config (not from the GGUF used on a different plane). No weighing, no
   numerator.
2. **KV bytes per token** = layers × (K dim + V dim) × precision × context
   length. Packet status: no hidden dims, layer counts, or KV precision for
   either FLM model. How to obtain: architecture fields from the same FLM
   manifest (or the upstream model card the FLM blob was converted from,
   cited, not assumed); KV precision from runtime flags/logs, verified by
   varying context on Axis 2 and checking the slope against the predicted
   bytes/token-of-context.
3. **The denominator's ceiling (what "50 GB/s" is a fraction of).** Packet
   status: no Strix Point / Ryzen AI 7 350 memory-bandwidth figure anywhere;
   the only memory statement is qualitative ("shared DDR5 — no bandwidth
   advantage over the CPU cores," RESULTS routing discussion). How to obtain:
   `dmidecode` memory-device records (configured MT/s, channels, rank) for the
   theoretical ceiling on *this host*, plus the APU memory-clock control state
   per trial; the ratio measured ÷ theoretical is the efficiency factor the
   upstream proposal must carry. Until then "~50 GB/s" has no utilization
   fraction and cannot be called "bound" against anything.
4. **Per-trial clocks for every decode run.** The harness already captures
   per-trial state (v0.10.0); apply it to decode. Without it, Falsifier 1b is
   untestable and the 14.3–14.8 tok/s range inherits the v0.10.0 machine-state
   caveat.

Deliberate non-goal of this design, agreeing with arm A: no DRAM-traffic
counter read is attempted. The busy% gate proved the driver's utilization field
unpopulated on 17f0; **[HYPOTHESIS]** a per-counter traffic read is likewise
unavailable, so bytes/token is *inferred* from artifact footprint + context
math, not observed — and the writeup must label that joint as inference from
configuration, not measurement.

### 1.4 Where I diverge from arm A

Arm A's two-axis sweep is correct; I keep it and tighten three joints:
(1) the pre-existing 2.55× matrix ratio is named as an unregistered pilot, not
left unmentioned; (2) §1.3 turns "bytes/token is inferred" into an itemized
shopping list with a source for each line — arm A states the weakness once,
I make it closable; (3) the phase-split below (§4.1) names exact tracepoints,
which arm A's grade card flagged as assumed rather than checked.

---

## 2. Evidential audit: is bandwidth-bound airtight?

**Not airtight. Current evidence excludes dispatch-bound decode; it does not
distinguish memory-bound from compute-bound from firmware-paced.** I concur
with arm A's verdict and sharpen each hole with the exact tracepoint that
closes it (event names from the single source of truth,
`src/xdna_trace/tracepoints.py` → `KNOWN_EVENTS`: `amdxdna_debug_point`,
`mbox_irq_handle`, `mbox_rx_worker`, `mbox_set_head`, `mbox_set_tail`,
`xdna_job`; `xdna_job` phase labels observed in the parser: `"job run"` →
`"signaling fence"`, plus `amdxdna_debug_point` phases `"job pushed"` /
`"job received"`; report sample: p50 16.32 ms, Mailbox IRQ 382 = 1.00/job).

What the packet supports:

- Lanes ~96% occupied, no dispatch gaps, stable ~3.03 jobs/token (BACKLOG):
  genuinely rules out *dispatch starvation* — the pipeline is full.
- Tracing overhead −0.36% under a real mixed workload (RESULTS): the instrument
  does not perturb the phenomenon.
- Runtime serializes concurrent requests (busy% gate: wall time linear at
  batch 1×/4×/8×): rules out request-handling as the limiter — one request
  alone already hits the ceiling.

Competing explanations not excluded, each with its closer:

1. **Compute-bound kernels (largest hole).** 96% occupancy measures fullness,
   not cause of fullness — compatible with lanes doing arithmetic. Only Axis-1
   scaling (§1.2) separates these; nothing in the packet does.
2. **Firmware-paced execution.** Mailbox IRQ 1.00/job means a firmware
   round-trip per job. **[HYPOTHESIS]** if per-job latency is dominated by a
   firmware-serialized dispatch→signal round trip rather than memory stalls,
   current traces look identical (full lanes, no gaps, uniform latency). The
   closer is exact: per-job `xdna_job` `"job run"`→`"signaling fence"` duration
   (kernel-visible execution) versus the `mbox_set_tail`→`mbox_irq_handle`→
   `mbox_rx_worker` bracket (firmware round-trip) versus fence-to-next-`job
   run` gap on the same hwctx lane (dispatch gap). If run-duration scales with
   weight bytes while the mbox bracket stays constant, Hypothesis B survives;
   if the mbox bracket dominates and is weight-invariant, the bound is firmware
   pacing and the upstream venue is the driver/firmware, not batching. No new
   tracepoints needed — all six events are already captured by `record`.
3. **Machine-state confound.** v0.10.0 precedent (CPU −23%, attribution OPEN);
   decode runs lack clock/thermal records. Cheap fix: per-trial capture already
   exists — apply it.
4. **Single-host, single-model external validity.** Stated everywhere (README
   §Measured results: one host Ryzen AI 7 350, n=3); the 50 GB/s figure inherits
   all of it.

**Verdict:** "bound by something host-side unfixable, upstream is the venue"
is well-supported. The *mechanism* (bandwidth vs compute vs firmware pacing)
is a three-way tie the current traces do not break. Keep the VISION's honest
label ("LABELED estimate, not proven") until §1.2 runs. Correction to a
possible misreading of the grade-card hint: the packet's real event names are
`xdna_job` (with `"job run"`/`"signaling fence"` phase text), `mbox_irq_handle`
et al. — there is no `xdna_job_run` / `xdna_mailbox_irq` / `dma_fence_signaled`
tracepoint in `tracepoints.py`. Any proposal citing those names should be
checked against the KNOWN_EVENTS list; §4.1 uses only names the parser
actually consumes.

---

## 3. T4 reference-case architecture (Goal 2), given the ceiling

Constraints from the packet (agreeing with arm A's set): decode ceiling-locked
⇒ prefill-dominant work only (VISION Goal 2: interactive decode "explicitly
does not promise"); runtime serializes concurrent requests ⇒ batching is
**intra-request**, and fleet math "must not claim batch-throughput gains"
(busy% gate incidental finding); short prompts pay a 2–3× per-token prefill
penalty (202–207 tok/s at 109 tokens vs 667 at 609, prefill ramp); quality
gates are load-bearing (embeddings cross-quant cosine FAILED at 0.9746 < 0.99;
ROUTING: iGPU 2.6× less energy, ~3× faster for embeddings).

### 3.1 Task selection

**Primary: batch document triage / safety-sink classification** — prompt in,
bounded structured verdict out (a handful of tokens). Maximally prefill-bound:
exercises the regime where the NPU wins on energy (decode-bound summarization:
NPU 8.0× less energy than CPU at the frozen boundary, RESULTS matrix) while
never leaning on the decode ceiling for more than a few tokens per item. Fits
the T4 posture in the packet: full corpus ≈ overnight batch, trickle phase at
arrival rate afterwards (BACKLOG soak-sampling ruling), model sees sanitized
views only (mail-agent VISION lane policy — PUBLIC/SYNTHETIC discipline
observed throughout this answer).

**Routed away, deliberately:** embeddings/classifier-building to the iGPU per
the ROUTING table until the NPU equivalence gate passes. Publish the routing
decision as part of the result — the matrix, not platform loyalty.

### 3.2 Batching shape

- **Document packing into one request:** concatenate N documents per prompt,
  one short generation per pack, targeting the ~600-token prefill sweet spot
  from the ramp. Pad deterministically; the ramp already disproved the
  pad-to-256-floor job-count hypothesis (pad cost is busy-time, not job-count),
  so the pad budget is cheap to characterize once.
- **One request in flight** — concurrency is pure loss under serialization.
  Throughput = items per pack ÷ pack wall time, measured end to end via
  `record -- <workload>` with correlate.
- **Sweet-spot sizing rule:** items-per-pack is set by tokens (fill ~600),
  not by a document count — the ramp's per-token cliff is denominated in
  tokens, so the packer budgets tokens and the trial count N falls out.

### 3.3 Quality gates (Goal 2 acceptance: throughput, energy/token, quality gate)

1. **Equivalence gate before deployment:** golden-set verdict agreement (or the
   cross-quant cosine where embeddings are involved) with a pre-registered
   threshold; FAIL routes the task to the fallback backend and is recorded in
   ROUTING. The embeddings FAIL is the precedent that this gate bites.
2. **Energy/item budget:** mJ/item from the power sidecar with the frozen
   return-to-baseline boundary (PROTOCOL rule — the decay tail is real energy).
3. **Trace-completeness gate:** every published number carries protocol, n, and
   caveats (VISION "benchmark theater" non-goal; mandatory PROTOCOL
   environment header).
4. **Regression anchor:** one fixture-backed baseline so a runtime change is
   caught by the offline suite, not by a human noticing the sink got slow;
   plus a return-to-baseline rerun rule before any published comparison.

---

## 4. Roadmap: the next xdna-trace capability that most unlocks upstream

Rank-ordered; each additive, stdlib-only, offline-fixture-testable per Goal 3
acceptance (`doctor → record → report → correlate → recover` shape preserved):

**1. Per-job phase decomposition (run vs signal-wait) — the top pick.**
Split each job's kernel-visible `xdna_job` `"job run"`→`"signaling fence"`
duration from the firmware bracket (`mbox_set_tail`/`mbox_set_head` →
`mbox_irq_handle` → `mbox_rx_worker`) and the fence→next-run lane gap, all from
the six already-captured events — no kernel change, no new capture path, and
the offline fixture suite already covers the parser shapes (kernel-evolution
tolerance via `probe()` drift detection is the established pattern). This
closes audit hole #2 with exact timestamps and produces the chart upstream has
never seen for XDNA: *where the milliseconds inside a decode job go*,
weight-scaling vs weight-invariant per phase. It is what turns the §1.2 sweep
from "our inference" into "our measurement + your mechanism" on issue #629 —
and if the mbox bracket turns out dominant, it redirects the contribution from
a batching proposal to a driver/firmware issue with the same evidence package.
That redirect option is why this capability outranks the sweep harness: it
determines *which* upstream contribution to make.

**2. `bench` sweep class implementing §1.2.** Pre-registered, outcome-mapped
model-size/context-length sweeps reusing per-trial state capture and the power
sidecar; output is the falsification table for Hypothesis B. The experiment and
the capability are the same code — this *is* the Goal 1 deliverable in tool
form.

**3. Cross-run comparison view.** Overlay two reports (same host, different
model/state): tok/s, jobs/token, p50, mJ/tok, clocks. Converts "is it slower
today?" into a diff — the workflow the README's evidence section asks for.
Cheap; build third.

**What not to build:** any decode-latency "optimizer" surface. The non-goal
guardrail is explicit — "We measure, we do not pretend" — and a tool view
implying host-side decode tuning misrepresents established physics.

---

## Rubric self-grade (per VISION grading rubric)

- **(a) Bandwidth ceiling correctly identified:** yes — respected as physics
  throughout (no host-side decode optimization anywhere); §1.3 itemizes exactly
  what is still missing to call the number proven, which is what VISION demands
  ("prove or refute that estimate rigorously").
- **(b) Upstream-actionable:** yes — falsifiable sweep with pre-registered
  outcome map targeting #629, plus the phase decomposition that either arms
  the batching/spec-decode proposal or redirects it to driver/firmware with
  the same evidence package.
- **(c) Fits the T4 lane:** yes — prefill-bound packed-batch classification at
  the measured ~600-token sweet spot, embeddings honestly routed to the iGPU
  per the matrix, overnight-batch + trickle phasing per the BACKLOG ruling, no
  interactive decode claim.

## Trace-back index

- §1.1 estimate scope: mail-agent BACKLOG performance section; VISION "Current
  lead candidate"; upstream issue #629 Hypothesis B.
- §1.2–1.3 numbers: RESULTS matrix (39.3 ± 1.0 / 15.4 ± 0.2 tok/s, TTFT
  487–544 ms / 983–1003 ms, mJ/tok ranges); prefill ramp (202–207 vs 667
  tok/s; 208-job chunks; hwctx lane mix; pad-hypothesis disproved);
  per-trial state capture (Amendment v0.10.0); busy% gate (0.0% utilization,
  1629→1878 mW, serialization, 17f0); overhead −0.36% (RESULTS); report
  sample (p50 16.32 ms, IRQ 382 = 1.00/job).
- §2–4 event names: `src/xdna_trace/tracepoints.py` KNOWN_EVENTS (packet
  §"source: src/xdna_trace/tracepoints.py"); phase labels from the parser
  sections (`parse.py` JOB_RE / completion pairing `"job run"` /
  `"signaling fence"`, `amdxdna_debug_point "job pushed"`); busy-window note
  "job run->signaling-fence pairs / window".
- Missing-number claims: "FLM quant undisclosed" (RESULTS, ROUTING);
  `embed-gemma:300m` "(quant unknown)"; cross-quant cosine 0.9746 < 0.99;
  "shared DDR5" (RESULTS routing); no Strix Point bandwidth figure in packet
  (verified by search — **[HYPOTHESIS]**-free statement of absence).
- T4 constraints: BACKLOG soak-sampling ruling; mail-agent VISION lane policy
  (sanitized views, PUBLIC/SYNTHETIC); Goal 2 acceptance (VISION).
