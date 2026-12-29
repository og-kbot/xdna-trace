# 0002 — E4 phase attribution: pre-registered thresholds and cycle rules

Date: implemented 2026-12-20; ADR recorded 2026-12-29. Status: accepted
(stages 1–2 done; stage-5 corrections applied). Full spec: DESIGN.md §E4.

## Context

Decode on XDNA2 via FLM costs ~3 jobs/token, and counters cannot say
which job eats the time. Two hypotheses fit the data: weight-streaming
(H1, fix in runtime batching/spec-decode) or firmware mailbox pacing
(H2, fix in driver/firmware). Choosing a venue upstream required a
decomposition whose thresholds could not be tuned after seeing results.

## Decision

1. `report --phases` decomposes decode jobs into per-token cycle
   positions. Verdict thresholds were fixed before any real capture:
   H1 fires when one position's median is ≥2× the others' and its
   share ≥50%; H2 when the firmware bracket dominates by either the
   same share test or a higher median. Everything else is reported
   as `uniform`/`inconclusive` — never forced to a verdict.
2. Cycle grouping is ordinal (position = index mod k, k = modal
   jobs/token); fractional drift (3.03/token) is reported, never
   equalized away.
3. Firmware mailbox pairing is temporal-nearest on channel. Kernel
   ≥7.3.9 dropped message id/opcode from the mailbox trace formats,
   so keyed pairing is impossible; ambiguity is counted (it reached
   3,930 of 17,580 brackets on the real capture) and withholds an
   H2 verdict when it would have fired.
4. Prefill is excluded per request, by gates in order: op-purity,
   lane-purity, duration-cadence; windows that keep prefill are
   labeled `span-inclusive-ordinal` in the output. Every mode and
   gate is disclosed in the report, never silently applied.
5. Cycle time after stage-5 correction: sum of per-request decode
   spans ÷ tokens, so inter-request idle cannot dilute shares
   (regression fixture pins this).

## Consequences

The first real capture gave position-2 dominance (53.0% of cycle,
57.1 ms median) with firmware at only 10% — H1 branch, not H2.
Verdicts live in benchmarks/RESULTS.md; a single-model or
synthetic-only verdict is explicitly a NOT-done outcome.
