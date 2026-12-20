# Blind strategist answer — arm E (Spark tier, blind run)

Scope: answered from `docs/VISION.md`, `docs/SPARK-PACKET.md` (full packet), and
`docs/SPARK-PROMPT.md` §3 only. No other arm files read. No code changes, no benchmarks.
Every claim below is trace-backed to a named packet section or explicitly labeled
**[hypothesis]**.

## 0. What the packet establishes (ground facts)

- Decode on the NPU for the measured 4B-class model: 14.3–14.8 tok/s, 3.03 jobs/token,
  lanes ~96% occupied, no dispatch gaps, ~1.38 W (mail-agent BACKLOG performance section).
- The ~50 GB/s effective weight-stream figure is a **LABELED estimate, not proven**
  (same section; upstream issue #629 Hypothesis B). VISION.md's lead candidate says the
  contribution is to "prove or refute that estimate rigorously."
- Tracing overhead is within noise (−0.36% under a real mixed workload; +0.38% on the
  warm micro-benchmark), so the trace itself is not the bottleneck (packet: Measured
  evidence, paired A/B 2026-12-08; RESULTS overhead gate).
- flm-server serializes concurrent requests: wall time scaled linearly with batch
  (3.8 s → 16.0 s → 32.3 s for 1×/4×/8×), and batch concurrency bought nothing on this
  stack (packet: busy% gate honest negative, 2026-12-12). The busy% column-utilization
  field reads 0.0% on this device/workload while power tracks load — the counter is
  unpopulated, not evidence of idleness.
- Prefill executes in fixed 208-job chunks with identical lane mix regardless of prompt
  fill (packet: prefill chunking 2026-12-09); a prompt-length ramp shows fixed dispatch
  structure with per-job work scaling (packet: prefill ramp 2026-12-13).
- Energy planes are asymmetric: NPU figures use the amdxdna driver plane (excludes CPU
  orchestration); CPU/iGPU use RAPL package-0. The citable headline is NPU 8.0× less
  energy per task than CPU at the frozen return-to-baseline boundary (packet: CPU rerun,
  iGPU column). Any tok/s or GB/s claim that mixes planes without stating so is invalid.
- Hard constraints (VISION.md non-goals; brief §3): no host-side decode optimization;
  PUBLIC/SYNTHETIC context only.

## 1. Experiment design: prove or refute the ~50 GB/s estimate

### 1.1 What the estimate actually claims (and what is missing)

A weight-stream estimate has the form
`bytes_per_token × tokens_per_second = bytes_per_second`, where bytes_per_token must
come from model weight size ÷ tokens under a stated reuse assumption (one full weight
read per decode step = the streaming regime). The packet gives tok/s (14.3–14.8) but
**does not state the pinned model file size, quantization, or bytes/token assumption
used for the ~50 GB/s figure**. That is the first gap: the estimate cannot be checked
without it.

**To obtain it:** record the exact model artifact (name, quant, file bytes, e.g. the
sha256-pinned gguf discipline already used in PROTOCOL-COMPARISON.md), state the
per-step byte count assumption explicitly, and show the arithmetic. No new hardware
needed — this is bookkeeping the repo already does for other artifacts.

### 1.2 The discriminating experiment (vary arithmetic intensity, hold everything else)

The bandwidth-bound hypothesis predicts: **decode step time is proportional to bytes
moved per step and invariant to arithmetic work per step.** Design:

- **Independent variable:** bytes streamed per decode step, varied two independent ways:
  (a) model size at fixed quant (e.g. 1B vs 4B FLM — packet already has gemma3-1b at
  ~39–40 tok/s and qwen3-4b at ~15 tok/s, consistent directionally but not a controlled
  sweep); (b) same architecture at different quants (wider bytes/token, same FLOPs/token
  class). Pre-register both sweeps before measuring, per the repo's PROTOCOL standard.
- **Controls (frozen):** host, kernel/amdxdna version, FLM version, AC power, warmup
  trial discarded (post-warmup rule), n=3 with IQR, request-level (a) and
  return-to-baseline (b) boundaries both reported.
- **Measured (trace-backed, already supported by the tool):** per-request tok/s
  (server telemetry + trace-side), jobs/token (correlate), lane occupancy / dispatch
  gaps (report), decode power (sidecar). Timing comes from the trace clock, never from
  power samples.
- **Falsification criteria (pre-state these):**
  - *Supports Hypothesis B (bandwidth-bound):* tok/s scales inversely with bytes/step
    across both sweeps (halving bytes/step ≈ doubles tok/s within a pre-stated band,
    e.g. ±15%), while jobs/token and lane occupancy stay flat and no dispatch gaps appear.
  - *Falsifies / bounds it:* tok/s does NOT track bytes/step (e.g. quant sweep changes
    bytes 2× but tok/s moves <10%), or gaps/occupancy change shape across the sweep —
    then the ceiling is elsewhere (dispatch, firmware IPC serialization, or per-job
    fixed cost; see §2).
- **Second falsifier already half-built:** the busy% gate proved flm-server serializes
  batches. If a future runtime ever batches, bandwidth-bound predicts near-linear
  throughput gain with batch size at fixed step time (weight reuse); no gain under real
  batching would refute streaming-bandwidth as the binding constraint.

### 1.3 Why this stops short of "proof" — and what would close it

Trace evidence shows *time structure* (no gaps, full lanes, jobs/token), not *bytes
moved*. True proof of a GB/s figure needs a memory-traffic counter the packet never
claims to have (the amdxdna power plane is energy, not traffic; column-utilization is
unpopulated). So the honest deliverable is: **a scaling law + a bounded estimate with
stated assumptions**, i.e. "tok/s ∝ 1/bytes-per-step across two independent sweeps,
consistent with ~X GB/s effective stream under stated reuse assumption Y" — which is
exactly the falsifiable design proposal VISION.md Goal 1 accepts. Label the GB/s number
an estimate until a traffic counter exists; do not let rounding turn it into a fact.

## 2. Evidential audit: is bandwidth-bound airtight?

**Verdict: strongly supported as the best available explanation, not airtight.** The
chain has three links; two hold, one is open:

1. **Not host/dispatch overhead: HOLDS.** Lanes ~96% occupied with no dispatch gaps
   means the NPU is fed continuously — idle-host or starved-dispatch stories are
   excluded by the trace itself. Tracing overhead within noise excludes observer effect.
2. **Not fixed per-job cost dominating: HOLDS WEAKLY.** 3.03 jobs/token is stable and
   step time is flat; but the packet's own prefill-ramp result is the cautionary tale —
   fixed dispatch structure with scaling per-job work was found there too, and the
   tested floor mechanism was *unsupported* (cause OPEN). The decode case has the same
   shape (fixed jobs/token, flat step), so a critic can fairly ask for the quant-sweep
   control in §1.2 before promoting "bandwidth" over "fixed per-step work."
3. **That the moved bytes are weights at ~50 GB/s: OPEN (labeled as such).** No traffic
   counter, no stated bytes/token assumption (see §1.1). Competing explanations not yet
   excluded by trace data alone:
   - **[hypothesis]** Firmware IPC serialization per step (fixed cost per token that
     happens to scale like model size because larger models emit more jobs) — excluded
     only if jobs/token is flat across the size sweep AND the quant sweep still moves
     tok/s (quant changes bytes, not job count).
   - **[hypothesis]** Activation/KV-cache traffic rather than weights dominating the
     stream — needs the context-length dimension: bandwidth-from-weights predicts step
     time flat in context length; KV-bound predicts growth. The packet's prefill-heavy
     vs short-decode cells (TTFT model-bound, ~60 ms extra on gemma3) suggest decode
     step time is context-insensitive, which favors weights, but a dedicated
     decode-step-vs-context-length slice is the clean test and is not in the packet.
   - **[hypothesis]** Power/thermal capping (~1.2–1.9 W decode band; 4B at lower power
     but longer time) — energy tracks time-at-load, and clocks rode constant in the
     sensor spike, so throttling is unlikely, but a clock-vs-step-time check across the
     sweep belongs in the pre-registration.

None of this reopens host-side optimization (physics ceiling stands regardless of which
memory-traffic story wins). It scopes the upstream claim to what the data can carry.

## 3. T4 reference-case architecture (Goal 2: batch-first safety sink)

### 3.1 Which tasks (fit the lane: prefill-bound, batch-tolerant, quality-gated)

From the packet's measured matrix: embeddings/prefill-bound work is where the NPU wins
(iGPU 2.6× less energy than CPU and ~3× faster; NPU cheapest but equivalence-gated),
while interactive decode is explicitly not promised (VISION.md Goal 2 acceptance).
So the T4 reference case is:

1. **Batch triage / classifier building** (primary): whole-corpus embedding +
   classification in overnight batch, trickle phase at arrival rate (matches the
   BACKLOG "one-and-done economics" note). Prefill-bound, latency-insensitive,
   throughput-metered.
2. **OCR spike** (secondary): image→text extraction batched, same shape.
3. **Stage-2-style scoring as batch jobs**, never interactive chat: every item runs the
   full pipeline per the operator's no-sampling ruling — measurement integrity over
   speed is already decided policy.

**[hypothesis, flagged]:** the embeddings equivalence FAIL (cross-quant cosine gate)
is the single biggest T4 risk — cheapest-energy means nothing if outputs differ. The
reference case must carry the cosine gate from Amendment v0.9.1 as a blocking quality
gate, not an advisory.

### 3.2 Batching shape (designed around serialization, not against it)

- **Sequential batch with per-batch energy accounting**, using the protocol's amended
  rule: one baseline → end-of-batch tail window, energy ÷ N (packet: batch semantics
  amendment; gemma3 end-of-batch tail +61% over request-level). Do not claim
  per-request tails inside a sequential batch — the tails run into the next request.
- **No concurrent-batch throughput claims** until a runtime that truly batches exists:
  the busy% gate proved linear wall-time scaling under flm-server serialization, so
  fleet math must use sequential economics (full corpus ≈ overnight batch).
- **Inter-request gaps ≥ measured decay time** when per-request figures are needed
  (the protocol's stated alternative), so return-to-baseline (b) is clean per request.
- **Prefill-chunk awareness:** the 208-job chunk quantization means short prompts pay
  2–3× per-token prefill penalty (packet: prefill ramp). Shape batches toward ~600+
  token segments where the penalty flattens — or pad/pack short items deliberately and
  report the packing rule. This is a routing caveat the packet already retains.

### 3.3 Quality gates (blocking, pre-registered)

- Equivalence: mean cosine ≥ 0.99 vs CPU reference on pinned artifacts (existing gate).
- Reproducibility ledger: env header (host, kernel, amdxdna, runtime, AC state, idle
  baseline) on every result; warmup trial discarded; medians ± IQR, n=3 minimum.
- Privacy invariant intact: RAW never leaves host; frontier sees sanitized views only
  (mail-agent VISION lane policy — HARD). The reference case is the local safety sink,
  so its acceptance run must demonstrate the lane boundary, not just tok/s.
- Success bar (VISION.md Goal 2): one end-to-end local workload with published
  throughput, energy/token, and quality gate — explicitly not interactive decode.

## 4. Tool roadmap (Goal 3: capability most unlocking upstream contribution)

Ranked by upstream-actionability per unit of work, respecting additive/stdlib-only/
offline-fixture constraints:

1. **Bytes-per-step accounting view (first).** A `report` addition that joins the
   pinned model artifact (size, quant) with measured jobs/token and tok/s to emit the
   §1 arithmetic as a labeled estimate with assumptions printed alongside — turning
   today's hand-derived ~50 GB/s into a reproducible, citable tool output with its
   caveats attached. This is the direct input to the issue-#629 design proposal (batching
   / spec-decode venue) and needs no new tracepoints: it is correlation + bookkeeping,
   fully testable against the offline fixture corpus. **This is the top recommendation.**
2. **Step-time-vs-context-length slice.** A benchmark class + report view that holds the
   model fixed and sweeps context length at fixed decode length, testing the
   weights-vs-KV prediction (§2, open link 3). Whichever way it lands, it either
   hardens or corrects the upstream proposal — the highest-evidence-value single run.
3. **Serialized-batch economics view.** A report mode that applies the per-batch (b)
   boundary rule and emits J/task and wall/task for sequential batches directly,
   so T4 fleet math stops being hand-derived. Supports Goal 2 acceptance runs.
4. **Equivalence-gate harness promotion.** Fold the cosine gate into the standard
   benchmark path so every future NPU-vs-CPU cell carries its comparability verdict
   (the embeddings FAIL must be impossible to silently drop).

Explicitly not proposed: host-side decode optimization, continuous monitoring views,
kernel changes, or any capability requiring hardware in CI without an offline replay
path (all excluded by VISION.md non-goals and Goal 3 acceptance).

## Self-grade against the rubric (honest)

- (a) Bandwidth ceiling: identified and respected; no host-side optimization proposed.
- (b) Upstream-actionable: the bytes-per-step view + pre-registered two-sweep scaling
  law feed directly into the issue-#629 batching/spec-decode proposal.
- (c) T4 lane fit: batch-first, prefill-bound, quality-gated; interactive decode
  explicitly excluded.
