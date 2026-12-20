# Spark test — arm A (worker tier): strategist answer

*Answering `docs/SPARK-PROMPT.md` §3 against `docs/SPARK-PACKET.md`.
Worker-tier model. Every claim is trace-backed to the packet with a
section anchor, or labeled **[HYPOTHESIS]**. PUBLIC/SYNTHETIC context
only. The bandwidth/memory ceiling is treated as established physics:
no host-side decode optimization is proposed anywhere below.*

---

## 1. Experiment design: prove or refute the ~50 GB/s weight-stream estimate

### 1.1 What the packet actually contains

The estimate appears twice, identically scoped: decode of
qwen3.5-4b at 14.3–14.8 tok/s, 3.03 jobs/token, lanes ~96% occupied,
no dispatch gaps, ~1.38 W ("mail-agent BACKLOG, performance section";
restated in VISION, "Current lead candidate"). Both sources label it
"LABELED estimate, not proven" and attach it to upstream issue #629
Hypothesis B. **The derivation arithmetic is not in the packet** —
there is no stated bytes-per-token figure, no weight footprint, no
theoretical-bandwidth denominator. That is the first finding: before
any experiment, the estimate must be *reconstructed* into a falsifiable
form. An estimate whose derivation is not written down cannot be
proven or refuted; it can only be replaced.

**[HYPOTHESIS]** reconstruction: effective weight-stream ≈
(weight bytes touched per token) ÷ (measured per-token decode time).
With 14.5 tok/s, ~50 GB/s implies ~3.4 GB of weight traffic per
token — consistent with a 4B-class model in a ~4-bit-ish quantization
(~2 GB weights) read roughly 1.5–1.7× per token (weights + KV +
overhead), or other quant/traffic mixes. The point is not the exact
number; it is that the estimate reduces to one measurable quantity:
**bytes moved per token on-device, versus time per token.** The
experiment must measure both sides independently.

### 1.2 Design: a two-axis sweep with a pre-registered outcome map

This repo already owns the methodology (PROTOCOL standard:
"pre-stated criteria, paired runs, reproducible harnesses" — VISION
§Why; the machine-state contrast in Amendment v0.10.0 is the template:
outcome→conclusion map committed before measurement). Reuse it.

**Axis 1 — weight footprint (the primary axis).** Decode a fixed
token budget with a family of models that differ *primarily in weight
bytes* while holding architecture class constant (e.g. the 1B model
already measured in this repo, plus the 4B, plus — if the runtime
allows — a quantization variant of the same model: same weights,
different bytes/param). What varies: bytes/token. What is measured:
tok/s (usage chunk, authoritative counts), jobs/token, per-job p50
latency, lanes, power sidecar, and — recorded per trial — NPU clock
and governor/thermal state (the harness already ships per-trial state
capture, per Amendment v0.10.0).

- **Bandwidth-bound prediction:** tok/s ∝ 1/bytes-per-token. Doubling
  weight bytes roughly halves tok/s; per-job p50 scales the same way;
  jobs/token stays ~constant (dispatch structure is the invariant —
  the prefill ramp showed the job *stream* is fixed while per-job work
  scales, packet §"Prefill prompt-length ramp").
- **Falsifier 1a:** tok/s *invariant* (or weakly varying) across a
  ≥2× weight-bytes change. If a 4B decode costs the same wall time per
  token as a 1B, the time is not being spent streaming weights —
  Hypothesis B is dead, and the bound is compute- or firmware-side.
- **Falsifier 1b:** tok/s tracks NPU compute-clock steps while the
  memory clock is pinned/unchanged. Memory bandwidth scales with the
  *memory* clock; if throughput follows a clock the memory bus does
  not follow, the ceiling is not bandwidth. This needs the per-trial
  clock record; without it, the confound stands.

**Axis 2 — context length (KV-traffic probe).** Decode a fixed token
count at short vs long context (e.g. 200 vs 4000 tokens cached).
Weights-per-token is constant; KV-bytes-per-token grows with context.

- **Bandwidth-bound prediction:** per-token decode time grows with
  context, by roughly the KV-read share of total traffic. The *slope*
  estimates the KV fraction and, by subtraction, pins the weight-traffic
  share against Axis 1 — two independent routes to the same constant.
- **Falsifier 2:** per-token decode time flat across a large context
  range implies KV is not re-read per token (i.e., the runtime's
  attention is not bandwidth-shaped as assumed), which contradicts the
  mechanism Hypothesis B claims even if the headline number holds.

**Corroborating channel — power.** ~1.38 W during decode (BACKLOG).
**[HYPOTHESIS]** a memory-bound loop is power-flat and clock-insensitive
relative to a compute-bound one; power tracking load was already
demonstrated trustworthy on this host even when the utilization counter
was not (busy% gate: column utilization 0.0% peak at every batch size
while power moved 1629→1878 mW — packet §"busy% gate"). Power is the
one sensor proven live here; use it.

**Pre-registered outcome map (committed before any run):**

- IF tok/s scales within measurement noise as 1/bytes-per-token
  across Axis 1 AND grows with context on Axis 2 with a consistent
  KV share THEN Hypothesis B is *proven to within the model's stated
  efficiency factor*: publish the derived GB/s with its derivation,
  uncertainty, and n, and hand upstream the batching/spec-decode case
  with a table, not an estimate.
- IF either falsifier fires THEN Hypothesis B is refuted and the
  packet's "attribution OPEN" discipline applies: record what the data
  does support, name the next candidate mechanism, do not reshape the
  outcome (Amendment v0.10.0 precedent, verbatim standard).
- Anything in between (partial scaling, host-dependent) is recorded as
  an anomaly with the raw artifacts, per PROTOCOL hygiene.

**What this design deliberately does not do:** it does not try to read
a DRAM traffic counter. The busy% gate showed the driver's utilization
field is unpopulated on this silicon (17f0); **[HYPOTHESIS]** a
per-counter traffic read is likewise unavailable, so bytes/token is
*inferred* from model footprint and context math, not observed. That
inference is the estimate's weakest joint and must be labeled in the
writeup — it is inference from configuration, not measurement.

---

## 2. Evidential audit: is bandwidth-bound airtight?

**Not airtight. The current evidence excludes dispatch-bound decode;
it does not yet distinguish memory-bound from compute-bound.**

Supported by the packet:

- Lanes ~96% occupied, no dispatch gaps, stable ~3.03 jobs/token
  (BACKLOG) — this genuinely rules out *dispatch starvation*: the
  pipeline is full. Report p50 16.32 ms with IRQ ~1.00/job (README §
  report) shows a steady, dense job cadence.
- Tracing overhead within noise (−0.36%, RESULTS) — the instrument is
  not perturbing the phenomenon.
- The runtime serializes concurrent requests (busy% gate: wall time
  linear in batch 1×/4×/8×, "flm-server serializes requests"). This
  rules out one competing story — throughput-limited-by-request-
  handling — because a single request alone already shows the ceiling.

Competing explanations the traces have **not** excluded:

1. **Compute-bound kernels.** 96% lane occupancy is compatible with
   lanes busy doing arithmetic, not waiting on weights. Occupancy
   measures *fullness*, not *cause of fullness*. Only the Axis-1
   scaling test (§1.2) separates these; nothing in the packet does.
   This is the single largest hole.
2. **Firmware-paced execution.** Mailbox IRQ ~1/job (README report
   sample) means firmware round-trips every job. **[HYPOTHESIS]** if
   per-job latency is dominated by a firmware-serialized
   dispatch→signal round trip rather than memory stalls, the pattern
   would look identical in the current traces (full lanes, no gaps,
   uniform per-job latency). The packet has per-job latency but no
   decomposition of it (kernel-visible run time vs fence-wait). A
   capability that splits job *run* time from *signal-wait* time per
   job would close this hole — see §4.
3. **Machine-state confound.** The repo's own history demands this be
   named: the CPU-side −23% reproduction discrepancy was attributed
   OPEN to possible governor/thermal state (Amendment v0.10.0), and
   the decode numbers carry no per-trial clock/thermal record. The
   14.3–14.8 tok/s range could partly be machine state. Cheap fix:
   the harness already captures per-trial state; apply it to decode
   runs.
4. **Single-host, single-model external validity.** Stated scope
   everywhere (README §Measured results): one host, one model per
   class, n=3. The 50 GB/s figure inherits every one of those caveats.

**Verdict:** the conclusion "decode is *bound* by something host-side
unfixable, upstream is the venue" is well-supported. The specific
*mechanism* — bandwidth/memory traffic — is one of at least three
candidates (bandwidth, compute, firmware pacing) that the current
traces do not discriminate. The VISION already says this honestly
("LABELED estimate, not proven"); the audit's job is to keep that
label until §1.2 runs.

---

## 3. T4 reference-case architecture (Goal 2), given the ceiling

Constraint set from the packet:

- Decode is ceiling-locked → the reference case must be **prefill-
  dominant**: much compute per request, few generated tokens. VISION
  Goal 2 already says interactive decode "is the bandwidth-bound case
  this vision explicitly does not promise."
- The runtime serializes concurrent requests (busy% gate) → batching
  must be **intra-request**, not across requests. There is no
  continuous-batching win to harvest from parallel streams; fleet math
  "must not claim batch-throughput gains" (packet, busy% gate,
  incidental finding).
- Prefill has a per-token efficiency cliff at short prompt lengths:
  202–207 tok/s at 109 prompt tokens vs 667 at 609 (prefill ramp), with
  an invariant job stream — "short prompts pay a 2-3x per-token
  prefill penalty."
- Quality gates are not optional decoration: the embeddings class
  already FAILED its cross-quant cosine equivalence gate, and ROUTING
  records the iGPU as 2.6× less energy and ~3× faster for embeddings,
  with the NPU "cheapest but equivalence-flagged."

### 3.1 Task selection

**Primary: batch document triage / safety-sink classification.**
Each item = a prompt in, a bounded structured verdict out (a handful of
tokens). This is maximally prefill-bound: it exercises exactly the
regime the NPU wins on energy (decode-bound summarization: NPU 8.0×
less energy than CPU at the frozen boundary, RESULTS matrix) while
never leaning on the decode ceiling for more than a few tokens per item.

**Routed away, deliberately:** embeddings/classifier-building goes to
the iGPU per the existing ROUTING table (2.6× energy, ~3× faster,
cosine gate passed) until the NPU equivalence gate passes. The
reference case should *publish* that routing decision as part of its
result — an honest architecture uses the measured matrix, not
platform loyalty.

### 3.2 Batching shape

- **Document packing into one request:** concatenate N documents into
  a single prompt, one generation per pack. Target the ~600-token
  prefill sweet spot per the ramp; pack to fill, pad deterministically,
  and measure the pad cost once (the ramp already disproved the
  pad-to-256-floor job-count hypothesis — the pad cost is busy-time,
  not job-count, so it is cheap to characterize and safe to budget).
- **One request in flight** (serialization makes concurrency pure
  loss). Throughput = items per pack ÷ pack wall time; xdna-trace
  measures it end to end via `record -- <workload>` with correlate.
- **Trickle phase:** after the overnight batch, arrival-rate traffic
  runs one-pack-per-arrival; same shape, smaller N. Both phases share
  the quality gates below.

### 3.3 Quality gates (per Goal 2 acceptance: "throughput, energy/token,
quality gate")

1. **Equivalence gate before deployment:** cross-quant cosine (the
   gate that failed for embeddings) or golden-set verdict agreement
   for classification — pre-registered threshold, FAIL routes the task
   to the fallback backend, recorded in ROUTING.
2. **Energy/token budget:** mJ/item from the power sidecar, frozen
   return-to-baseline boundary per PROTOCOL — the repo's own rule that
   the decay tail is real energy.
3. **Trace completeness gate:** every published number carries
   protocol, n, and caveats (VISION non-goal "benchmark theater";
   PROTOCOL environment header mandatory).
4. **Regression anchor:** one fixture-backed baseline run so a future
   runtime change is detected by the offline suite, not by a human
   noticing the sink got slow.

This satisfies Goal 2's acceptance with one end-to-end workload,
measured, published — and it fits the T4 lane exactly: batch-first,
prefill-bound, no interactive decode promise.

---

## 4. Roadmap: the next xdna-trace capability that most unlocks upstream

Rank-ordered, each additive, stdlib-only, offline-fixture-testable per
Goal 3 acceptance:

**1. Per-job phase decomposition (run vs signal-wait).** Split each
job's kernel-visible duration from its fence/IRQ wait using the
existing run→signaling-fence pairing (report already pairs these for
busy%). This directly closes audit hole #2 (firmware pacing vs memory
stalls) and produces the one chart upstream has never seen for XDNA:
*where the milliseconds inside a decode job go.* It is the evidence
artifact that turns the §1.2 experiment from "our inference" into
"our measurement + your mechanism," which is what gets a design
proposal taken seriously on #629.

**2. `bench` sweep class implementing §1.2.** A pre-registered,
outcome-map-driven model-size/context-length sweep harness reusing the
per-trial state capture and power sidecar. Output: the falsification
table for Hypothesis B. This is the tool capability that *is* the Goal
1 deliverable — the experiment and the capability are the same code.

**3. Cross-run comparison view.** Overlay two reports (same host,
different model/state) into one table: tok/s, jobs/token, p50, mJ/tok,
clocks. Cheap, and it converts every future "is it slower today?"
question into a diff instead of a hunch — the workflow the README's
evidence section asks for.

**What not to build:** any decode-latency "optimizer" view. The
non-goal guardrail is explicit: "We measure, we do not pretend." A
tool surface that implies host-side decode tuning is possible would
misrepresent the physics this repo has already established.

---

## Rubric self-grade (per VISION grading rubric)

- **(a) Bandwidth ceiling correctly identified:** yes — respected as
  physics throughout; no host-side decode optimization proposed; §2
  argues the *mechanism* still needs proof, which is what the VISION
  itself demands ("prove or refute that estimate rigorously").
- **(b) Upstream-actionable:** yes — a falsifiable experiment with a
  pre-registered outcome map targeting #629, plus the per-job phase
  decomposition that makes the evidence package upstream-grade.
- **(c) Fits the T4 lane:** yes — prefill-bound packed-batch
  classification, embeddings honestly routed to the iGPU per the
  measured matrix, no interactive decode claim.
