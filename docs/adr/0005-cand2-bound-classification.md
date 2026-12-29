# 0005 — CAND2: bound classification by aggregate per-token ratio

Date: implemented 2026-12-27 (amendments v1.1, v1.2); ADR recorded
2026-12-29. Status: accepted — original per-layer verdicts
INVALIDATED by review; the aggregate path superseded them. Full
spec: DESIGN.md §CAND2.

## Context

CAND1 showed decode time is nearly all device-side, and the driver
emits no per-job DMA/compute/firmware signal. "The bottleneck is
memory" was belief. Floors from model shape and machine constants
turn that belief into a falsifiable verdict: measured ≈ floor means
physics; measured ≫ floor means the stack spends time the model
doesn't explain, and the residual becomes the next target.

The first implementation matched duration clusters to model layers
per-token. Review rejected it with three quantitative findings:
device brackets include queue-behind-previous-job time (1.62×
double-count in a 3-job cycle), ~3 jobs/token against ~180
GEMMs/token makes per-layer matching structurally void, and the
tok/s gate made H3 unreachable whenever armed. All three were real.

## Decision

1. Primary verdict is aggregate: R_agg = T_token / Σ_floors over the
   full declared layer set. Bands stay pre-registered (H1 [1.0,1.5]
   with DRAM floor binding; H2 symmetric; H3 above 2.0); moving a
   threshold after seeing data is out of bounds.
2. Per-job execution time uses the de-queued primitive
   (end − max(sent, previous end on lane)); its sum must equal the
   lane union — the review's C1 finding is reproduced as a test.
3. Per-layer cluster matching is demoted behind a structural gate:
   it only runs when jobs/token ≥ modeled layers/token, and the
   force-matching behavior is gone. Clusters may be unmatched.
4. T_token prefers firmware telemetry (FLM's `decoding_duration`
   via correlate), then de-queued device time, then raw span —
   labeled `telemetry` / `span-dequeued` / `span-raw` in output,
   because span-based numerators over-reported by up to 3× on
   polluted captures.
5. Model metadata is an explicit operator file, gated (Σ layer bytes
   within [0.5×,1.5×] of blob size) and copied verbatim into output.
   The verdict is withheld, with the named reason, when data is
   missing. Observed-slower-than-floor is the H3 measurement, not a
   metadata error; observed-faster-than-floor is impossible and
   flags suspect metadata.
6. H3 redirects rather than concludes: the output names the remaining
   suspects (firmware execution, fixed per-job overhead, mailbox
   queueing, throttling, driver gaps) and which instruments cover
   them in this capture.

## Consequences

Preliminary corrected number (placeholder metadata, disclosed):
R_agg ≈ 4.0 vs full-blob floor — H3 direction. Effective bandwidth
~12.6 GB/s against ~50 GB/s microbenchmarked; neither published
floor explains decode time. "Largely memory" is retired pending a
telemetry-basis rerun. The failed first design stays in the archive
as the worked example of why pre-registered thresholds and review
gates exist.
