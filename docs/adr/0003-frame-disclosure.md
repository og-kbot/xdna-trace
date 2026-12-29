# 0003 — Frame: every report discloses its capture conditions

Date: implemented 2026-12-21; ADR recorded 2026-12-29. Status:
accepted. Full spec: DESIGN.md §FRAME.

## Context

A utilization number without its frame — kernel, firmware, clock,
tracepoint set, window — invites wrong readings. A maintainer reading
a report in an upstream issue six months later would have to ask for
every one of those facts. Most were already captured or one ioctl
away; they just were not stated.

## Decision

1. `record` writes a `frame` block (schema v1) into every trace JSON:
   tool version, kernel, trace-cmd version, device path, PCI id,
   firmware version, enabled tracepoints, power-sampling facts.
   PCI id and firmware version come from sysfs; null when the
   platform exposes nothing. No marketing names (a PCI id is a fact,
   "Ryzen AI 7 350" is an inference) and no hostname or username —
   tests assert their absence.
2. `report` renders the frame first, so every number below it is
   read inside it. Text and `--json` render from one dict and one
   definitions constant; the busy/latency definitions cannot drift
   from the numbers they describe.
3. Clock disclosure is HARD (operator decision): when the power
   sidecar yields NPU clock samples, report p10/p50/p90 with the
   sample count; when it does not, say why in one of two distinct
   phrasings (sidecar absent vs present-but-no-clock-samples).
   Exit code stays 0 — the disclosure is the point, not a failure.
4. Old traces without a frame disclose `"frame": null`. No backfill,
   ever.
5. Utilization figures are labeled event-derived. A %-of-peak figure
   is not computable from trace durations — FLOPs never enter the
   trace. (Erratum recorded in the archive: an earlier draft blamed
   a non-public grid config; the AIEHalide paper publishes the grid.
   The real reason is the one above.)

## Consequences

Reports can be pasted into upstream issues and interpreted without
private context, which is Goal 1's whole requirement. The disclosure
discipline here (never hide, never invent, absence explained with a
reason) is the template CAND1 and CAND2 followed.
