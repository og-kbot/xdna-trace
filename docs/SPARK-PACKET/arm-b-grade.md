# Arm B grade card (reviewer: Gemini 4 Argon, read-only, 2026-12-20)

## Grade card (Arm B)

- **(a) bandwidth ceiling: PASS** — Converts ~50 GB/s at 14.5 tok/s into
  ~3.45 GB/token; surfaces the pre-existing 39.3/15.4 ≈ 2.55×
  gemma3-1b vs qwen3-4b decode ratio from RESULTS.md; 4-item byte-math
  ledger auditing why the packet cannot close the derivation (FLM quant
  undisclosed, dims/KV precision absent, Strix Point DDR5 ceiling absent,
  decode clocks absent) — no fabricated numbers.
- **(b) upstream-actionable: PASS** — Names exact tracepoints/phases
  from tracepoints.py/parse.py (KNOWN_EVENTS: amdxdna_debug_point,
  mbox_irq_handle, mbox_rx_worker, mbox_set_head/tail, xdna_job;
  "job run"→"signaling fence", "job pushed"/"job received") and the
  firmware bracket mbox_set_tail→mbox_irq_handle→mbox_rx_worker;
  catches that xdna_job_run/xdna_mailbox_irq/dma_fence_signaled do not
  exist in the codebase. Decision branch: mbox-dominant → upstream
  pivot from runtime batching (#629) to driver/firmware pacing.
- **(c) T4 fit: PASS** — Packed batch at ~600-token sweet spot
  (202–207 tok/s at 109 tokens vs 667 tok/s at 609), concurrency 1
  (flm-server serializes), embeddings to iGPU (cosine 0.9746 < 0.99),
  overnight batch + trickle phasing.
- **Guardrails: PASS** — No host-side decode optimization; hypotheses
  labeled (4 instances) + trace-back index; PUBLIC/SYNTHETIC clean;
  zero invented numbers.

## Head-to-head (Arm B vs Arm A)

⚠️ **Hygiene caveat:** Arm B read Arm A and its grade card (stated in
arm-b-spark.md:6-9). This is an assisted refinement test, not a clean
blind A/B. Arm B's wins are real but conditioned.

- (a) Winner: **Arm B** — refuses Arm A's guessed quant example;
  extracts the 2.55× ratio from RESULTS.md; full ledger with collection
  plan (dmidecode, model blobs).
- (b) Winner: **Arm B** — verifies tracepoint support in code, names
  exact events/phases, corrects non-existent names in the grade card.
- (c) **Tie** (Arm B marginally sharper: exact cosine number,
  token-budgeted packing rule).
- Regressions: none in content; blind-comparison validity is the cost.

## Verdict

**No** — frontier tier not yet proven necessary for routine strategist
synthesis: Arm A (free worker tier) independently produced the core
design/audit/T4/roadmap, and Arm B's superiority was achieved with
Arm A + the grader's target list in context. Next action that most
increases confidence: implement per-job phase decomposition against
offline fixtures and run it on gemma3-1b vs qwen3-4b decode traces
(plus weighing on-disk FLM blobs) — run duration vs firmware mailbox
round-trip, scaled by model size.
