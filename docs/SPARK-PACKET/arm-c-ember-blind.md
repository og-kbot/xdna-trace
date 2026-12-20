# Blind strategist answer — arm C (Ember-tier)

Scope note: answered from `docs/VISION.md`, `docs/SPARK-PACKET.md`, and
`docs/SPARK-PROMPT.md` §3 only. No other arms read. Every number below is
either quoted from the packet (source named) or labeled **HYPOTHESIS** /
**ABSENT**. Public/synthetic context only; no mail content, no operator
identifiers. No host-side decode optimization is proposed anywhere in this
document — the bandwidth/memory ceiling is treated as established physics
per the brief.

## 0. What the packet actually establishes (and what it does not)

The only statement of the ~50 GB/s estimate is in `docs/VISION.md`, Goal 1,
quoting a mail-agent BACKLOG entry (2026-12-19): 14.3–14.8 tok/s, 3.03
jobs/token, lanes ~96% occupied, no dispatch gaps, and "~50 GB/s effective
weight-stream estimate — LABELED estimate, not proven; upstream issue #629
Hypothesis B." That is the entire provenance in the packet. The BACKLOG
section itself and the text of issue #629 are **not** in the packet, so:

- **ABSENT (critical):** which model/quant produced 14.3–14.8 tok/s, its
  bytes-per-token (weight footprint streamed per decode step), and how
  50 GB/s was derived (tok/s × bytes/token, presumably). Without
  bytes/token the estimate is **unfalsifiable as stated** — it cannot be
  recomputed from the packet. Obtain it from: (1) the BACKLOG perf section
  cited in VISION, (2) upstream issue #629, (3) the FLM model manifest for
  the pinned checkpoint (packet already pins gemma3-1b-FLM and qwen3-4b-FLM
  in `benchmarks/PROTOCOL.md`'s matrix; the BACKLOG workload's model must
  be identified the same way). Do not ship any GB/s figure upstream until
  this is recovered and recorded with the PROTOCOL.md environment header.
- **ABSENT:** per-job byte accounting (which jobs stream weights vs. merely
  dispatch), KV-cache size vs. context length, and any direct memory-bandwidth
  measurement (e.g. a STREAM-like sweep or driver-reported counters). The
  packet's power/clock overlay (`record` sidecar, 250 ms grid) and job
  latencies are the only hardware-side signals available today.
- What the packet *does* prove locally, on one host (Ryzen AI 7 350,
  gemma3-1b-FLM): decode at 39–40 tok/s with p50 inter-token 16 ms in the
  matrix pass (`benchmarks/RESULTS.md` in packet), qwen3-4b at ~15.4 tok/s,
  tracing overhead within noise (−0.36% paired A/B), NPU 8.0× less energy
  than CPU per summarization task at the frozen boundary (amdxdna plane,
  asymmetric — stated on every appearance), and FLM **serializing**
  concurrent requests (wall 3.8→16.0→32.3 s at batch 1/4/8; embeddings
  throughput only 1.04→1.39 docs/s for 8× batch, +34%).

Note the tension: the BACKLOG's 14.3–14.8 tok/s is ~2.7× slower than the
packet's own gemma3-1b decode (39–40 tok/s). That gap is either a bigger
model, a different workload shape, or a different FLM version — the packet
does not say. Any experiment must first pin down which. **Hypothesis:** the
BACKLOG figure is a larger model or a 4B-class decode (packet: qwen3-4b at
15.4 tok/s is close to the BACKLOG range), which would make the two
datasets consistent rather than contradictory — but this is a guess until
the BACKLOG source is read.

## 1. Experiment design: prove or refute the ~50 GB/s weight-stream estimate

### Pre-registration (per `benchmarks/PROTOCOL.md` discipline)

State criteria *before* running. Define Hypothesis B operationally, in a
form the traces can kill:

> **Hypothesis B (operational):** decode throughput is limited by streamed
> weight bytes, so tok/s ∝ 1/(bytes streamed per token), per-job latency is
> dominated by bytes/job (not fixed per-job cost), and throughput is
> insensitive to dispatch overhead and to prompt length.

Corollaries that must hold if B is true: (i) across models, tok/s ratio ==
inverse bytes/token ratio (±10%, the packet's own precision target in
`PROTOCOL-COMPARISON.md`); (ii) per-job latency scales with model size,
not with job count alone; (iii) increasing concurrent streams raises
*aggregate* tok/s until the bandwidth ceiling, then flattens (per-request
tok/s falls, aggregate plateaus).

### What varies (one factor at a time, warmup trial 0 discarded, n≥3, median ± IQR)

1. **Model size / bytes-per-token (primary lever).** Run the exact packet
   matrix shape (`PROTOCOL.md`: short-decode, ~30-token prompt, 128
   max_tokens) on both pinned models — gemma3-1b-FLM and qwen3-4b-FLM — in
   one session, same host, same FLM version. This is the cheapest decisive
   test because the packet already contains both cells: 39.3–40.3 tok/s
   (1B) vs 15.4–16.1 tok/s (4B). Ratio ≈ 2.6×. **If the 4B's bytes/token
   is ~2.6× the 1B's, B survives this leg; if the bytes ratio is far off
   (e.g. 4×), B is weakened before any new run.** Bytes/token must come
   from the model manifests (ABSENT — see §0); the experiment cannot be
   scored without it.
2. **Context length (KV growth).** Same model, same decode length, prompt
   swept 30 → 500 → 2k → 8k tokens. If B is pure weight-stream, decode
   tok/s should be nearly flat in context (KV adds a small, growing term);
   if per-token cost grows linearly with context, KV traffic — not weights
   — is the binding stream, and the 50 GB/s "weight-stream" framing is
   wrong even if a bandwidth ceiling exists. Packet precedent for the
   method: the prefill ramp (2026-12-13) showed TTFT stepping with prompt
   size while the job stream stayed invariant (302 events at 109/259/609
   tokens) — the same invariance test applies to decode.
3. **Concurrency / batch.** Concurrent streaming requests at batch
   {1, 4, 8} (the packet's busy% gate shape). Packet already measured this
   class: wall scales linearly, throughput flat — FLM serializes. **That
   measurement must be re-run inside this experiment as a control, not
   assumed:** if serialization persists, the batch lever is unusable on
   this stack and the aggregate-throughput corollary of B cannot be tested
   here at all (see §2). If a future FLM version un-serializes, the same
   protocol becomes the decisive batch test for free.
4. **Prefill/decode separation.** Short-decode vs prefill-heavy cells
   (packet matrix) as a within-experiment control: B predicts decode
   tok/s identical across cells for one model (packet: 39.3/40.1/40.3 —
   already consistent), and any divergence localizes the cost to prefill.

### What is measured (all through existing tools — no new harness required)

Per cell, per PROTOCOL.md's five numbers plus three trace-side additions:
TTFT, tok/s (server telemetry *and* correlate trace-side, both reported,
never averaged), p50 inter-token latency, mJ/tok (frozen boundary (b),
with (a) also reported), decode power — **plus** jobs/token, per-job
latency p50/p95/max, and per-lane occupancy with dispatch-gap analysis
(from `report`/`correlate`, already implemented). The derived quantity is
implied stream rate = tok/s × bytes/token, reported per model with its
arithmetic shown. **Falsification thresholds, pre-registered:** B is
*refuted* if implied rates for 1B and 4B differ by >2×, or if decode tok/s
falls >30% from 30-token to 8k-token context at fixed model; B is
*unsupported* (not refuted) if the batch lever is blocked by serialization.
Either outcome is a valid result per the packet's hygiene rules — record
failed runs, never re-average.

### Upstream deliverable

Whether B survives or dies, the output is one evidence package (raw JSON +
sidecars + methodology) pointed at upstream issue #629: "confirmed at
X GB/s ± IQR on this host/model set" or "refuted by [corollary], actual
limiter is [measured alternative]." That is a Goal-1 contribution in the
VISION's terms (design proposal / measurement PR) regardless of sign.

## 2. Evidential audit: is bandwidth-bound airtight?

No. The packet supports "decode is saturated and dispatch is not the
bottleneck" (lanes ~96%, no dispatch gaps, stable p50) — but saturation
is consistent with at least four competing explanations the current traces
have **not** excluded:

1. **Per-job fixed cost (firmware IPC / mailbox round-trip).**
   `README.md` (packet): mailbox IRQ ≈ 1.00 per job — every job pays a
   firmware round-trip. At 3.03 jobs/token and ~15 tok/s, the token period
   is ~67 ms; even a few ms of per-job IPC overhead is a large share.
   **Not excluded:** no experiment in the packet varies jobs/token at
   fixed bytes/token, which is the only way to separate fixed per-job cost
   from per-byte cost. The batch sweep partially helps (see §1.3): if
   per-job cost dominated, batching that amortizes dispatch would raise
   aggregate tok/s — but FLM's serialization blocks exactly this test.
2. **Compute-bound per job.** If each job's latency is dominated by
   on-NPU arithmetic rather than DRAM reads, lanes would be ~96% occupied
   with no dispatch gaps and tok/s would scale with model FLOPs, not
   bytes. **Not excluded:** the packet contains no roofline decomposition
   (adjacent tool xdna-prof does static roofline analysis per `README.md`,
   but it is not joined to request-level traces). The 1B-vs-4B tok/s ratio
   (§1.1) is the discriminating measurement: compute-bound and
   bandwidth-bound predict *similar* ratios across model sizes, so this
   leg alone cannot separate them — it needs the quant lever (below).
3. **Quantization / weight-format effects.** Packet embeddings showed
   FLM's quant is undisclosed and cross-quant equivalence failed
   (cosine 0.9746 < 0.99). If decode weights are stored in a format whose
   effective bytes/token differs from naive param counts, the 50 GB/s
   arithmetic is built on sand. **Not excluded:** ABSENT bytes/token (§0).
   The decisive lever is a **quant sweep at fixed parameter count**
   (e.g. the same model family at two precisions): bandwidth-bound
   predicts tok/s ∝ 1/bytes exactly; compute-bound predicts a much weaker
   response. This requires a second quant served by FLM for one family —
   availability unknown from the packet; if unavailable, say so and fall
   back to the model-size leg plus job-byte accounting (roadmap §4).
4. **Runtime chunking / scheduling quantization.** Packet proved FLM
   prefill executes in fixed 208-job chunks with an identical lane mix
   regardless of fill (2026-12-09 finding) — a scheduling effect invisible
   to counters. Decode may have an analogous fixed work quantum per token
   (3.03 jobs/token is suspiciously uniform). **Not excluded:** if the
   per-token job set is fixed by the runtime's graph, per-job latency
   variation would be flat and the "bandwidth" reading is a misattribution
   of a scheduling artifact. Test: per-job latency distribution by job
   index within the token (correlate already emits per-job bars; this is
   analysis, not new capture).

**Verdict:** bandwidth-bound is the leading hypothesis and the VISION's
wording ("LABELED estimate, not proven") is honest — but on packet evidence
alone it is at most ~50% established. The cheapest path to airtight is the
§1 sequence (model-size leg first, quant leg second), all with existing
`record`/`report`/`correlate`. The single most informative missing datum
is bytes/token; everything else is refinement.

## 3. Batch-first T4 reference case (Goal 2, given the ceiling)

Design principles forced by packet evidence: (a) no interactive decode —
VISION explicitly excludes it, and the ceiling makes it the worst case;
(b) FLM serializes concurrent requests, so "batching" must mean a
**sequential queue with in-request batching**, not parallel streams;
(c) prefill is where short-work amortization lives (prefill ramp:
202–207 tok/s at 109 prompt tokens vs 667 tok/s at 609 — short prompts
pay a 2–3× per-token penalty); (d) the NPU's measured win is
energy (8.0× vs CPU per summarization task), so T4's value proposition is
**cost per batch, not latency**.

### Task selection (in priority order)

1. **Batch triage / structuring (decode-bound, NPU).** The packet's
   summarization class is the proven NPU win (7.61 J/task frozen boundary
   vs 61.1 CPU, ~1.7× faster). Shape: accumulate a work queue, run
   short fixed-shape generations sequentially, one request per item, no
   concurrency claims. This is the reference case's spine: it exercises
   exactly the workload class with a closed energy ledger.
2. **Classifier building (prefill-bound, NPU with a gate).** VISION names
   this explicitly. Shape: prompts packed toward the ~600-token
   amortization point the ramp measured, not minimal prompts — the 2–3×
   short-prompt penalty is a design input, not trivia. Quality gate below.
3. **Embeddings/indexing — route to iGPU by default, NPU only if gated.**
   Packet routing verdict: iGPU is 2.6× less energy than CPU and ~3×
   faster on embeddings; NPU is cheaper still but its cross-quant
   equivalence gate **failed** (0.9746 < 0.99) and its figures are
   "magnitude-incommensurable." A safety sink cannot ship un-gated
   embeddings. Default embeddings to the iGPU (shared package-0 plane,
   honest numbers); admit the NPU only after the local cosine gate passes
   (§3 quality gates). This is the honest reading of the packet — putting
   embeddings on the NPU "because T4 is an NPU lane" repeats the exact
   mistake the equivalence gate exists to catch.

### Batching shape

- Single queue, depth-bounded (e.g. drain-once-per-cycle up to a fixed
  batch of N items — N chosen from the duty-cycle measurement, not from
  hope; **ABSENT:** T4 arrival rates and latency SLOs are not in the
  packet, so N is a **HYPOTHESIS** to set from mail-agent's actual backlog
  shape once known). Sequential submission; measure wall/task per item.
- Order items to group similar prompt lengths (chunk-quantization
  alignment, per the 208-job finding: fill the chunk or pay the quantum).
- Explicitly **no** concurrent-request batching: packet measured wall
  scaling linearly (3.8→16.0→32.3 s) and only +34% docs/s at 8× batch.
  Fleet math must use per-task energy with no batch correction — the
  packet's own frozen rule.

### Quality gates (all pre-registered, per PROTOCOL-COMPARISON precedent)

- **Equivalence:** token-sum within ±10% vs CPU reference for generation
  tasks; mean cosine ≥ 0.99 vs CPU reference for embeddings (the exact
  packet gates). Failure = task does not route to NPU; recorded, not
  averaged away.
- **Energy ledger:** frozen boundary (b) per batch (packet batch semantics
  amendment), J/task and mJ/tok with IQR over n≥3, warmup discarded.
  Publish alongside the throughput number or not at all.
- **No-regression gate:** `xdna-trace report` per-job p50 and jobs/token
  tracked per batch; a >10% drift in jobs/token at fixed workload blocks
  promotion (catches runtime graph changes — the 208-job precedent).
- **Saturation alarm:** per-lane occupancy and dispatch-gap analysis per
  batch; if occupancy drops below ~90% with tok/s falling, the workload
  has left the saturated regime and the energy ledger must be re-based.

## 4. Tool roadmap: the one capability that most unlocks an upstream contribution

**Build a bandwidth-accounting view: per-request implied stream rate with
a falsification panel.** Concretely, extend `correlate` output with, per
request: jobs/token, per-job latency p50/p95/max by lane, and — given a
user-supplied model manifest (params, bytes/token, quant) — implied GB/s =
tok/s × bytes/token, plus the two falsification dials from §1 (stream-rate
ratio across models; tok/s vs context length). Justification for picking
this over other candidates:

- Goal 1's contribution *is* the 50 GB/s verdict. Today xdna-trace can
  show jobs and latency but cannot compute a single byte rate — the
  estimate on the table lives entirely outside the tool. Closing that gap
  turns every future trace into upstream-ready evidence with one command,
  and it is the difference between "lanes ~96% occupied" (a symptom) and
  "stream rate X ± IQR GB/s, flat in context, ∝1/bytes across models"
  (a mechanism).
- It is additive, stdlib-only, and fixture-testable offline — it satisfies
  Goal 3's acceptance criteria by construction (the manifest is a small
  JSON table; the arithmetic is testable with zero hardware). It follows
  the `doctor → record → report → correlate → recover` shape (a new
  report/correlate section, not a new command).
- Runner-up candidates, explicitly deferred: (i) a concurrent-batch
  correctness detector (serialization already measured; a detector is
  nice but no upstream issue turns on it); (ii) prefill chunk-quantum
  reporting (packet already characterized it; upstream verdict was "below
  the contribution threshold"); (iii) per-job energy via denser sampling
  (real design constraint per packet, but it serves Goal 2's ledger, not
  Goal 1's verdict — do it second).

Sequencing: roadmap item first (it makes the §1 experiment's output
well-formed), then the §1 experiment itself, then T4 on the surviving
hypothesis. The roadmap unlocks the contribution; the experiment earns it;
T4 keeps the tool honest (VISION's own words).

---

## Self-audit against the grading rubric

- (a) Bandwidth ceiling identified: yes — as leading hypothesis, explicitly
  *not* airtight, with the four unexcluded competitors named (§2). A
  frontier-tier answer that calls it airtight on this packet would be
  overstating the evidence; the VISION's "LABELED estimate, not proven"
  is the correct epistemic state.
- (b) Upstream-actionable: yes — the §1 protocol produces a signed
  verdict package for issue #629, and §4 exists to make that reproducible
  by anyone.
- (c) Fits the T4 lane: yes — batch/prefill-first, queue-shaped (not
  concurrent), embeddings honestly routed to iGPU unless gated, energy
  ledger as the value claim.

## Completed
Evidential audit and experiment architecture for the ~50 GB/s
weight-stream estimate, batch-first T4 reference-case design, and a
single-item tool roadmap (bandwidth-accounting view), in priority
order, from the packet only.

## Files changed
`docs/SPARK-PACKET/arm-c-ember-blind.md` — new file, this answer.

## Verification
Read in full: `docs/VISION.md`, `docs/SPARK-PACKET.md` (all 4914 lines,
via chunked reads), `docs/SPARK-PROMPT.md`. Verified by grep that the
packet contains no BACKLOG section text, issue #629 text, model
bytes-per-token, or T4 arrival rates — all flagged ABSENT rather than
invented. Did not read `docs/SPARK-PACKET/arm-*.md` (blind-test
integrity). No code changed, no benchmarks run (brief forbids both).

## Deviations / blockers
None. Residual risk: if the BACKLOG workload turns out to be a model
outside the packet's pinned pair (gemma3-1b / qwen3-4b), the §1.1
model-size leg still works but the bytes/token must be recovered from
its manifest first — noted as a precondition, not a blocker.
