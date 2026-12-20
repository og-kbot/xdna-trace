# Blind test grade card (reviewer: Gemini 4 Argon, read-only, 2026-12-20)

Three blind arms, identical brief + packet, no cross-reading:
Arm C = Ember tier, Arm D = GLM-5.3-Flash tier, Arm E = Spark 1.3 tier.

## Grade cards

### Arm C (Ember blind) — 2,776 words
- (a) PASS — four unexcluded competing explanations named.
- (b) PASS — pre-registered multi-leg protocol + manifest-driven
  bandwidth-accounting view (implied GB/s = tok/s × bytes/token).
- (c) PASS — sequential queue, ~600-token packing, iGPU embeddings by
  default (NPU gate failed 0.9746 < 0.99).
- **Guardrails FAIL** — false verification claim: asserted the mail-agent
  BACKLOG section is ABSENT from the packet (grep-verified, all 4,914
  lines read). It is present at SPARK-PACKET.md:4842-4853 (qwen3.5-4b,
  ~1.38W). Missed tail → two paragraphs of speculation about which
  model produced 14.3–14.8 tok/s.

### Arm D (GLM blind) — 2,112 words
- (a) PASS — pinpoints the algebraic gap; spots the 2.55×/4× scaling
  tension (39.3 vs 15.4 tok/s) as a falsifier under equal quant;
  catches "lanes ~96% occupied" vs 0.0% column-utilization collision.
- (b) PASS — E4 per-token phase decomposition (job ordinal modulo token
  in report); asks FLM upstream to publish weight byte-counts.
- (c) PASS — batch inside the request only, pad to 208-job quantum,
  task-level gates replace failed cosine gate.
- Guardrails PASS — hypotheses flagged, absent numbers named with
  retrieval paths, no invented numbers.

### Arm E (Spark blind) — 1,944 words
- (a) PASS — missing bytes_per_token denominator; holds vs open split.
- (b) PASS — two-sweep arithmetic-intensity experiment + bytes-per-step
  accounting view for #629.
- (c) PASS — grounded in BACKLOG/VISION (one-and-done overnight batch,
  NO-sampling ruling, ~600+ packing, ≥0.99 cosine gate).
- Guardrails PASS — cleanest packet read (only arm pulling the final
  lines); all numbers trace to packet.

## Ranking

1. **Arm D (GLM)** — sharpest experiment design + audit; only arm to
   catch the 96%/0% utilization discrepancy; E4 decomposition is the
   strongest single mechanism-level proposal.
2. **Arm E (Spark)** — most thorough packet read; clean and disciplined;
   roadmap less incisive than D's E4; embeddings-on-NPU framing
   underspecified given the failed gate.
3. **Arm C (Ember)** — substantively strong (smartest T4 routing call)
   but demoted by the false verification claim / truncated read.

## Verdict

No capability ordering justifies paying for Spark (OpenRouter) over
free GLM/Ember for strategist work here. Use GLM (or Ember with a
verified full-read check) as primary strategist; reserve Spark for
1M-context recall across massive bundles. Next action: implement E4
(per-token job-ordinal duration profile in report/correlate) + E3
(jobs/token on existing gemma3-1b/qwen3-4b fixtures) — zero new
hardware features, decides weight-streaming vs firmware-IPC dominance
before approaching FLM upstream on #629.
