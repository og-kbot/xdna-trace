# Vision — xdna-trace: from profiler to FOSS vector

*Grounding document. This file states what the project IS and where it
is going; `README.md` states how to use it, `CHANGELOG.md` what changed.
Where code or tooling disagrees with this file, change the code.
Created 2026-12-20.*

## Why this project exists

The AMD Ryzen AI (XDNA2) NPU is broadly unused silicon. The small
community of developers building on it — Lemonade/FLM and similar
runtimes — has no profiler that can answer *why* a workload is slow.
Counters show "NPU busy"; nobody can show the causal mechanism.
xdna-trace exists to be that instrument: it captures kernel jobs and
firmware IPC events with microsecond timestamps, correlates them to
requests, and produces evidence a human can act on.

Proven by measurement, not assertion:

- **Tracing is free.** Paired A/B under a real workload: traced vs
  untraced decode within noise (−0.36%, `benchmarks/RESULTS.md`).
- **Causality a counter cannot give.** FLM prefill executes in chunks
  of exactly 208 jobs with an identical lane mix regardless of prompt
  fill — the reason shorter prompts didn't get faster. Invisible to
  nvtop, visible only in the trace.

## The 3-part vision

1. **A FOSS contribution.** xdna-trace is a vector into the open-source
   ecosystem around AMD XDNA — upstream driver, runtime, or Lemonade.
   The tool's findings should land as bug fixes, PRs, or design
   proposals in the projects it profiles, backed by data gathered
   under proper software-engineering rigor (pre-stated criteria,
   paired runs, reproducible harnesses — the `benchmarks/PROTOCOL.md`
   standard this repo already follows).
2. **An NPU reference case / local app.** A live use-case that
   exercises the NPU as a local safety sink and classifier builder
   (mail-agent's T4 lane: batch-first, prefill-bound work on-device,
   frontier models see sanitized views only). This is a **nice-to-have**,
  not a hard requirement — but it is the proving ground that keeps
   the tool honest about real workloads.
3. **A growing xdna-trace capability set.** Each investigation that
   produces a finding also produces a tool capability: a new
   correlation, a new benchmark class, a new report view. The tool
   compounds; the ecosystem's tooling gap is the opportunity.

## The ecosystem vantage (2026-12-27, operator regroup)

The project's opportunity is larger than the tool. Millions of
NPU-PCs ship into 2027; the silicon is largely idle or running
'nifty-tier' demo apps (blur, transcription, translation). The
criticism "no apps, therefore dead end" mirrors the early-CUDA era —
apps cannot precede the silicon to write against, and the missing
layer is the ecosystem between silicon and applications: tooling,
knowledge, runtimes, patterns. xdna-trace is our first instrument and
our first contribution, but the research program now serves
ECOSYSTEM opportunity-finding, not tool-gap hunting:

- Contributions may land anywhere in that ecosystem — driver docs,
  runtimes, benchmarks, knowledge artifacts, reference apps — and
  need not involve xdna-trace at all.
- Research is product/market aware: shipment forecasts, the app
  inventory (what actually uses the silicon, and at what tier),
  the developer-stack inventory (what one can write against XDNA2
  and where the friction is), the Lemonade/FLM model catalog, and
  the future-work signals already harvested from the literature.
- Direction candidates enter the BACKLOG like any requirement:
  named gap class, evidence, audience, effort. The tool does not
  get features because a paper mentioned them.

## Goals and acceptance criteria

### Goal 1 — FOSS contribution (primary)

A contribution lands in one of: upstream `amdxdna` driver, Lemonade /
FLM runtime, or an adjacent project, in one of these forms:

- **Bug fix** — a defect identified by trace evidence, fixed and
  regression-tested upstream.
- **PR** — a measurement, benchmark, or tooling improvement merged
  upstream, with methodology documented to this repo's PROTOCOL
  standard.
- **Design proposal** — a written proposal (e.g. batching /
  spec-decode venue for the decode bandwidth ceiling) whose claims are
  trace-backed and falsifiable.

*Acceptance:* the contribution is merged, or formally acknowledged
with a concrete next step, by the upstream maintainers. Evidence
packages (raw traces, parsed JSON, methodology) are reproducible from
this repo alone.

*Current lead candidate:* decode is bandwidth/memory-bound
(mail-agent BACKLOG, 2026-12-19: 14.3–14.8 tok/s, 3.03 jobs/token,
lanes ~96% occupied, no dispatch gaps; ~50 GB/s effective
weight-stream estimate — LABELED estimate, not proven; upstream
issue #629 Hypothesis B). The contribution is to **prove or refute**
that estimate rigorously and hand upstream the batching/spec-decode
case — or whatever the data actually supports.

### Goal 2 — Live reference case (nice-to-have)

mail-agent (or a successor local app) running a real NPU workload as
its local safety sink: classifier building, OCR spike, or batch
triage on-device, with xdna-trace measuring every stage.

*Acceptance:* one end-to-end local workload measured by xdna-trace
with a published result (throughput, energy/token, quality gate).
*Not* required: interactive decode performance — that is the
bandwidth-bound case this vision explicitly does not promise.

### Goal 3 — Tool growth

Each goal-1/goal-2 investigation ships a durable capability in
xdna-trace (correlation, benchmark class, report view, or adapter),
with tests and docs, following the existing `doctor → record →
report → correlate → recover` shape.

*Acceptance:* capabilities are additive, stdlib-only, and covered by
the offline fixture suite. No capability that requires hardware to
*test in CI* is accepted without an offline replay path.

## Non-goals (square-peg guardrails)

- **Host-side decode optimization.** The bandwidth ceiling is in the
  memory subsystem. No host-side change in this repo will make
  autoregressive decode faster; optimization effort belongs upstream
  (batching, spec-decode, quantization-aware runtimes). We measure,
  we do not pretend.
- **Interactive NPU serving as a product goal.** T4 interactive use is
  a revisit trigger, not a target.
- **Benchmark theater.** Every number shipped with this tool carries
  its protocol, n, and caveats (see `benchmarks/RESULTS.md` style).
  A finding without a repro is a hypothesis, labeled as such.

## Strategist brief (Spark / frontier tier)

For a high-level architect review (Muse Spark 1.3 on OpenRouter,
`meta/muse-spark-1.3`, or equivalent), the context packet is
PUBLIC/SYNTHETIC only — repo code, benchmark results, BACKLOG perf
section, upstream issue references. No mail content, no operator
identifiers, ever. Precedent: mail-agent backlog #14 (~35–40k token
review bundle).

Questions for the strategist, in priority order:

1. Design the experiment that proves or refutes the ~50 GB/s
   weight-stream estimate. What varies, what is measured, what
   falsifies Hypothesis B?
2. Audit the evidential chain: is the bandwidth-bound conclusion
   airtight from current data, or is there a competing explanation
   the traces haven't excluded?
3. Given the ceiling, architect the batch-first T4 reference case
   (Goal 2): which tasks, what batching shape, what quality gates?
4. Roadmap for xdna-trace (Goal 3): which next capability most
   unlocks upstream contributions?

Grading rubric (Ember-on-Go vs Spark-on-OpenRouter, same brief):
(a) correctly identifies the bandwidth ceiling; (b) proposes
something upstream-actionable; (c) fits the T4 lane. If the frontier
tier doesn't beat the worker tier on this rubric, the tier isn't
justified for this work — record that honestly and move on.

## Triage decision (2026-12-21, operator)

Reviewed end-to-end after the E4 spike; recorded here so future
sessions do not re-litigate:

- **#629 evidence comment: SHELVED.** Draft v3
  (`docs/ISSUE-629-COMMENT-DRAFT.md`, commit `0be5e80`) is banked
  in-repo, NOT posted. Rationale: no identified defect in open
  code (dominant cost is device-side weight streaming inside
  the fused layer kernel); maintainer uptake speculative;
  minimal-value activity for a 1-dev/1-architect/1-tester team.
  Revisit only if maintainers request trace data or a related
  PR opens the door.
- **amdxdna tracepoint documentation patch: LIGHT-TOUCH CONTINUE.**
  Submitted to dri-devel 2026-12-12 (commit `946aff4a9` in the
  local kernel tree; thread:
  https://lore.kernel.org/dri-devel/sashiko-outbox-273738@kernel.org/
  — operator-supplied 2026-12-21, bot-walled from agent network,
  unverified here). Already-submitted concrete deliverable:
  shepherd only if review feedback arrives; one polite ping if
  silent by mid-January 2027, then close. No proactive chasing.
- **Performance thread: CLOSED (2026-12-21, operator).** Decode
  latency root-caused (queueing on serialized server + prompt
  length, both fixed; swap/CPU/tracing exonerated by induction).
  Remaining per-token cost is weight-streaming physics
  (~36–40 GB/s effective, no host-side lever). Do not reopen as
  NPU-throughput work; reopen only as workload-shape change
  (structured short-output classification) inside mail-agent.
- **Redirected effort:** mail-agent classifier quality gate
  (`mail-agent/NEXT-SESSION-CLASSIFIER-BRIEF.md`) and xdna-trace
  user traction (releases, external issues) — greener pastures
  over upstream archaeology. FOSS contribution (Goal 1) now rides
  primarily on the doc patch above.
