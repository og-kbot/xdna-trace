# Arm A grade card (reviewer: Gemini 4 Argon, read-only, 2026-12-20)

## Grade card

- **(a) bandwidth ceiling: PASS** — Treats the ceiling as hard physics
  (no host-side decode optimization anywhere), while catching that the
  ~50 GB/s figure lacks a written derivation in the packet. Two-axis
  sweep (weight footprint vs context length) + audit ("occupancy
  measures fullness, not cause") directly answer the VISION demand to
  prove/refute Hypothesis B rather than taking the estimate on faith.
- **(b) upstream-actionable: PASS** — Two concrete deliverables aligned
  with `benchmarks/PROTOCOL.md` and Goal 1/3 acceptance: (1) a
  pre-registered sweep class turning the #629 estimate into a
  falsifiable table ("a table, not an estimate"), (2) per-job phase
  decomposition (run vs signal-wait) — "the one chart upstream has
  never seen for XDNA". Minor: §4.1 assumes fence pairing can split
  run from signal-wait without checking tracepoint granularity.
- **(c) T4 fit: PASS** — Strictly batch-first/prefill-dominant
  (bounded structured verdicts, no interactive decode); intra-request
  packing at the ~600-token sweet spot (runtime serializes concurrent
  requests); embeddings routed to iGPU per ROUTING table (2.6× energy,
  ~3× faster); pre-registered equivalence + return-to-baseline gates.
- **Guardrails: PASS** — No host-side decode optimization; unmeasured
  claims labeled **[HYPOTHESIS]** (5 instances; one gap in §4.1);
  PUBLIC/SYNTHETIC only, zero mail content or identifiers.

## Overall

An unusually strong worker-tier baseline. The bar for Spark is now
explicit: **quantitative and tracepoint specificity** — exact byte
math (quant format, KV precision/dimensions, LPDDR5x ceiling on Strix
Point `17f0`) and exact tracepoint names (`xdna_job_run`,
`xdna_mailbox_irq`, `dma_fence_signaled`) for the run-vs-wait split.
If Spark only matches this qualitative synthesis, the frontier tier
is not justified for strategist work.
