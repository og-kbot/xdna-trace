# Arm D — GLM-tier strategist answer (BLIND)

Senior-architect review of xdna-trace against the §3 brief. Constraint honored:
no host-side decode optimization is proposed anywhere in this document; the
memory-subsystem ceiling is treated as the fixed boundary all designs live
under. Every claim is trace-backed to the packet (cited by section) or
explicitly labeled **[HYPOTHESIS]**. Every number the packet does not contain
is named as absent, with the way to obtain it.

---

## 1. Experiment design: prove or refute the ~50 GB/s weight-stream estimate

### What the estimate is, and what the packet does and does not establish

The packet states the claim precisely: decode at "14.3–14.8 tok/s, 3.03
jobs/token, lanes ~96% occupied, no dispatch gaps; ~50 GB/s effective
weight-stream estimate — LABELED estimate, not proven" (Vision §Goals, backlog
2026-12-19, upstream issue #629 Hypothesis B). The derivation chain is
`tok/s × bytes/token = GB/s`. The packet contains tok/s (measured) but **does
not contain bytes/token**: the FLM checkpoints' quantization is explicitly
"undisclosed" (Amendment v0.9.1 pins `embed-gemma:300m` quant "unknown"; the
same runtime serves the chat models). The packet also **does not contain the
host's DRAM theoretical/peak bandwidth** for the Ryzen AI 7 350 (KRACKAN)
platform. So the ~50 GB/s number is currently an inference with two unmeasured
inputs. Say exactly that in any upstream write-up; it is the strongest thing
about the claim's current status.

**How to obtain the missing numbers without inventing them:**
- bytes/token: (a) ask FLM upstream to publish per-checkpoint weight
  byte-counts (a legitimate upstream ask, and itself a contribution vehicle);
  or (b) measure it indirectly via the model-size experiment below, which
  bounds bytes/token without disclosure; or (c) for the llama.cpp columns
  (CPU/iGPU, pinned Q4_K_M GGUF with known sha256), bytes/token IS derivable
  from the file — the packet lacks the file sizes, obtainable by re-running
  the pinned harness and recording `stat` of the GGUFs. Not a substitute for
  the FLM number, but a same-SoC cross-check on the DRAM ceiling.
- DRAM peak: platform specification sheet (LPDDR5x/DDR5 speed grade for this
  SKU). Obtainable from published spec; not measurable by xdna-trace and not
  asserted here.

### The experiment (pre-registerable, protocol-shaped)

Design it exactly like the repo's existing gates: criteria stated before
running (PROTOCOL.md discipline), median ± IQR over n≥3, all runs recorded.

**E1 — Model-size scaling (the core falsification test).** Bandwidth-bound
decode predicts tok/s ∝ 1/bytes(token): doubling weight bytes halves tok/s,
at any compute clock, because every token must stream the weights once.
The packet already contains one free data point: gemma3-1b long-decode
39.3 tok/s vs qwen3-4b long-decode 15.4 tok/s (matrix pass 1) — a **2.55×
ratio for a nominal 4× size ratio**. Under strict bandwidth-bound decode with
equal quantization, that is a falsifier; under *different* quantizations
(which is the actual FLM situation, quant undisclosed) it is uninterpretable.
That uninterpretability is itself the finding: **the experiment that
resolves Hypothesis B requires at least two FLM checkpoints with KNOWN
byte sizes.** Protocol: same shape (fixed ~30-token prompt, 512 max_tokens,
PROTOCOL.md matrix class long-decode), 1B and 4B, n=3 each, power sidecar on,
trace on (it is free, −0.36%, RESULTS.md §Interleaved). Report per-cell
implied bandwidth (tok/s × candidate bytes/token) as a *range* across
candidate quants {4-bit, 8-bit} rather than a point. Falsifies Hypothesis B
if: implied bandwidth is not constant across model sizes under ANY consistent
quant assignment, or implied bandwidth exceeds platform peak (impossible
⇒ something other than weight streaming dominates).

**E2 — Context-length invariance.** Weight-stream-bound decode predicts
tok/s roughly invariant as KV cache grows; KV-bandwidth-bound or
attention-compute-bound predict degradation with context. Vary context
{0.5k, 2k, 8k, 32k} at fixed output length, fixed prompt (~30 tokens so
prefill stays in one 208-job chunk — see RESULTS.md §prefill chunking for
the chunk structure). Measure decode tok/s (correlate, decode-only span —
the tool already separates decode spans from prefill, README §correlate
span semantics). Falsifies pure weight-stream Hypothesis B if tok/s falls
with context at fixed weights.

**E3 — Dispatch-overhead exclusion (kill the competing explanation, see §2).**
Decode p50 is ~16 ms/job for 1B, ~36 ms/job for 4B (matrix pass 1), with
mailbox IRQ ~1.00/job (README §report example). Per-job firmware round-trip
cost is a candidate alternative to bandwidth. The discriminator is
**jobs/token sensitivity**: Hypothesis B predicts tok/s independent of
jobs/token at fixed bytes/token; a dispatch-overhead-bound model predicts
tok/s ∝ 1/(jobs/token × per-job overhead). Measure decode across the
existing 1B vs 4B cells *and* record jobs/token per cell (correlate already
outputs per-request job counts). The packet lacks jobs/token for the 4B
matrix cells — obtainable by re-running the pinned matrix with correlate on;
state this as a required data point, do not guess it.

**E4 — Per-token phase decomposition (tool capability, upstream-facing).**
The 3.03 jobs/token figure implies decode tokens decompose into multiple
jobs with distinct durations. Extend `report` to emit a per-job-index
duration profile within a token (job ordinal modulo token). If one job
species carries ~all the time and others are ~constant firmware overhead,
the bandwidth attribution lands on that species and the overhead on the
rest — a much sharper upstream claim than "decode is slow". Fixture-testable
offline from existing capture formats (Goal-3 compatible).

**What counts as falsified, pre-stated:**
- (i) E1 implied bandwidth inconsistent across sizes under all plausible
  quant assignments → weight-stream estimate refuted as stated; report
  which mechanism the residuals point to.
- (ii) E2 shows ≥20% tok/s decay across the context ramp → KV/attention
  term is material; the "~50 GB/s weight-stream" framing understates the
  model and the upstream proposal changes accordingly.
- (iii) E3 shows tok/s tracks jobs/token, not bytes/token → dispatch/
  firmware-bound; Hypothesis B dead; upstream issue #629 gets a
  refutation with data, which is as valuable as a confirmation.

---

## 2. Evidential audit: is bandwidth-bound airtight?

**Not airtight. Consistent, not conclusive.** Ranked gaps:

1. **The bytes/token input is unmeasured.** The ~50 GB/s figure divides by a
   quantization the packet says is undisclosed (§1). Until bytes/token is
   bounded, the estimate is an order-of-magnitude argument, not a
   measurement. This is the single largest hole.
2. **The per-job firmware round-trip is not excluded as a co-dominant
   term.** Measured: mailbox IRQ ≈ 1.00/job, p50 16.3 ms/job on the 1B
   decode example (README §report), 3.03 jobs/token (backlog). If a
   material fraction of each 16–36 ms job is firmware IPC latency rather
   than memory traffic, "lanes ~96% occupied" measures *occupancy*, not
   *bandwidth*. The trace currently cannot split a job's duration into
   traffic vs IPC wait — no tracepoint exposes it. [HYPOTHESIS, flagged as
   such: IPC wait is a minority fraction.] E3/E4 above are the tests.
3. **The model-size scaling already deviates from naive bandwidth scaling**
   (2.55× measured vs 4× predicted, matrix pass 1). Explanations that keep
   Hypothesis B alive: different quant per model (unknown), attention/KV
   terms scaling differently from weights, fixed per-token overhead
   amortizing differently across sizes. Explanations that kill it:
   kernel-efficiency differences, scheduling quantum effects. The packet
   does not contain enough to choose — and the repo's own precedent (WO-2:
   governor hypothesis tested and UNSUPPORTED, attribution stays OPEN,
   Amendment v0.10.0) is the right standard: label it OPEN, run E1–E3.
4. **Serialization is a runtime property, not evidence about bandwidth.**
   The batch-concurrency finding (wall 3.8→16.0→32.3 s for 1×/4×/8×,
   RESULTS.md §busy% gate) shows flm-server serializes requests. That
   tells us nothing about the per-request memory ceiling and should never
   be cited as support for it (and, correctly, isn't in Vision §Goals).
5. **Column utilization is 0% on this silicon** (busy% gate, honest
   negative) — so "lanes ~96% occupied" in the backlog line and the 0%
   column-utilization gate come from different quantities. Any upstream
   document must define which utilization metric carries the 96% claim;
   the packet does not. Ambiguity here is exactly the kind of thing a
   maintainer will probe first.
6. **What the traces HAVE established solidly** (credit where due, all
   measured): no dispatch gaps at ~96% lane occupancy (backlog); tracing
   is free (−0.36%, paired interleaved A/B); prefill chunk quantization at
   exactly 208 jobs with fixed lane mix (RESULTS.md §causality); decode
   spans cleanly separable from prefill (correlate span semantics); power
   tracks load while utilization counters do not (busy% gate + sensor
   spike). The causal-instrument foundation for the experiment is in place.
   What is missing is the *denominator* — bytes — not the *numerator* —
   time.

Verdict: proceed to E1–E3 before writing any upstream proposal with "~50
GB/s" in the title. If E1 confirms constancy across two known-byte models,
the claim graduates from estimate to measurement and the batching/
spec-decode design proposal (Goal 1 acceptance path) becomes strong. If it
refutes, the refutation plus E4's decomposition is itself the upstream
contribution — a data-backed correction to issue #629.

---

## 3. T4 reference-case architecture (batch-first, prefill-bound, on-device)

Design under two measured facts that bound everything: **(a)** the NPU
runtime serializes concurrent requests — request-level batch buys nothing
(3.8/16.0/32.3 s linear wall, busy% gate) and the embeddings endpoint's
in-request batch buys only +34% docs/s at batch 8 (1.04→1.39, WO-3 table);
**(b)** prefill executes in fixed 208-job chunks with identical lane mix
regardless of fill (RESULTS.md §causality), and short prompts pay a 2–3×
per-token prefill penalty vs ~600-token prompts (prompt-length ramp).

Architecture, therefore:

**Task selection.** Prefill-bound, throughput-tolerant, quality-gated
work — exactly the T4 lane: (1) safety-sink classification (text →
label/score over a fixed label set); (2) corpus embedding/indexing;
(3) batch triage summaries. Explicitly exclude: interactive decode
(non-goal, Vision §Non-goals).

**Batching shape.** Batch *inside the request*, never across requests:
few worker processes, each submitting N-item embedding/classification
requests (the only batch lever FLM exposes), sized so a submission is an
integer multiple of the 208-job chunk where possible — partial chunks burn
the same lane time as full ones, so padding to the chunk quantum converts
wasted silicon into useful work. Queue at the application layer, feed the
NPU a single serialized stream (serialization is the runtime's contract;
fighting it forks processes for zero measured gain). Target prompts near
the ~600-token sweet spot; where the classifier's natural input is short,
aggregate documents into composite prompts to escape the 2–3× short-prompt
penalty (measured, prompt-length ramp).

**Quality gates.** The embeddings cross-quant cosine gate FAILED
(0.9746 < 0.99, WO-3) — so embedding-similarity-to-reference is NOT an
available gate for the NPU plane, and pretending otherwise would repeat
the exact error the protocol forbids. Gate at the task level instead:
- classifier: accuracy/F1 on a fixed labeled synthetic validation set,
  threshold pre-registered before the run (PROTOCOL discipline);
- embeddings: *downstream-task* gate (retrieval hit-rate on a synthetic
  corpus), not raw-vector cosine, with the cross-quant caveat stated on
  every published figure;
- energy: mJ/doc and docs/s per PROTOCOL-COMPARISON, plane labels on every
  number, frozen boundary (b) named;
- published acceptance per Goal 2: one end-to-end workload with
  throughput + energy/token + quality gate, all three trace-backed.

**Instrumentation.** Every stage under `record → report → correlate` with
the power sidecar; energy per stage, not just per request. This is the
reference case's second function: it keeps the tool honest about a real
batch workload, per Vision Goal 2.

---

## 4. Roadmap: the next capability that most unlocks upstream contribution

Ranked by upstream leverage per unit of tool work:

1. **Per-token job-phase decomposition report (E4 above).** It converts
   "decode is bandwidth-bound" from a hypothesis into a decomposed claim:
   which job species, how many bytes implied, how much IPC overhead. No
   counter interface can produce it; it is unique to the trace; it is
   offline-fixture-testable (Goal 3 compliant); and it is the evidence
   artifact an upstream maintainer can act on without re-running
   anything. Highest priority.
2. **A bandwidth-attribution view**: given (user-supplied) model byte
   counts per checkpoint, `report`/`correlate` emits implied GB/s per
   decode span with the estimate labeled as derived (the repo already has
   the derived-figures discipline — power module, D3 "labeled derived,
   never fabricated"). Tool stays honest; upstream gets a number they can
   check against platform specs.
3. **Concurrent-request attribution.** The join currently claims all jobs
   in a window to one lane's span (README §join semantics). Proving the
   serialization mechanism *at the driver level vs the runtime level*
   (are jobs interleaved at the tracepoint layer even when the server
   serializes?) requires attributing overlapping request spans correctly.
   That turns "flm-server serializes" from a wall-clock observation into
   a layer-attributed finding — upstream-actionable for either the
   runtime or the driver scheduler.
4. **A second correlation adapter** (generic span contract already
   documented, README §non-goals): each new consumer proves the contract
   and widens who can file evidence-backed issues upstream.

Skip, deliberately: busy% overlay (gate FAILED on this silicon — power is
the working proxy and is already integrated), live monitoring (non-goal),
and anything resembling decode-speed work on the host (forbidden and
futile under the ceiling).

**Top recommendation for the next concrete action:** run E1 with two
known-byte FLM checkpoints (after asking FLM upstream to publish the
quant/byte metadata — that ask, with the E1 protocol attached, is itself
the first upstream touchpoint and costs one email).
