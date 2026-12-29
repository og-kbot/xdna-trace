# 0004 — CAND1: submit/device latency split, with honest ambiguity

Date: implemented 2026-12-27; ADR recorded 2026-12-29. Status:
accepted. Full spec: DESIGN.md §CAND1.

## Context

`report`'s latency line (run→fence) conflates host-side submission
cost with device-side execution. A slow token could not be blamed:
driver-queue stall or NPU execution? The kernel already emits both
boundary events; the parser already stores them; only report
arithmetic was missing.

## Decision

1. The existing fence-keyed pairing is extended, not forked: each
   pair records `sent_ts` when present. Submit bracket = run→sent;
   device bracket = sent→fence.
2. The semantics are taken from the driver source, not assumed:
   `sent to device` is attempted-submit (emitted on the unconditional
   path, including firmware-post failure), and `signaling fence` is
   handler-entry, microseconds before the actual fence signal.
   Neither is described as more than it is.
3. Jobs that cannot be classified are counted and disclosed, never
   attributed time and never dropped: `n_no_fence` (failed submit or
   truncated capture — indistinguishable), `n_anomaly` (fence
   without sent — unexpected per source), and the review amendment's
   `n_no_run` / `n_run_only` strays (capture opened mid-job; dropped
   event).
4. Text and `--json` render from one summary dict and one
   `SPLIT_DEFINITIONS_NOTE` constant. Old traces without
   sent-to-device events get the section omitted with a note, exit 0.

## Consequences

First real capture (runs/npu-120s): submit p50 0.024 ms vs device
p50 40.66 ms — decode time is essentially all device-side. That
finding, not intuition, is what motivated CAND2's bound analysis.
