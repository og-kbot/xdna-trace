# 0001 — DESIGN.md is an archive; decisions live in ADRs

Date: 2026-12-29. Status: accepted.

## Context

`docs/DESIGN.md` grew into a 1043-line compendium holding four features'
full specs (E4, FRAME, CAND1, CAND2) plus their amendment history.
It is the only place several durable decisions are written down, but
nobody reads a tome; code and tests cite its section anchors
(`docs/DESIGN.md §E4`, `§FRAME`, `§CAND1`, `§CAND2`) in ~15 places.

## Decision

- Decisions are recorded here, in `docs/adr/`, one short record per
  decision, append-only. Numbering is sequential; a superseded ADR is
  marked as such and never edited in place.
- `docs/DESIGN.md` is a verbatim archive of the original per-feature
  specs. Its section anchors stay stable so code citations keep working.
  It gains no new features; new decisions get ADRs.
- Evidence (verdicts, numbers, capture records) stays in
  `benchmarks/RESULTS.md` and `docs/BACKLOG.md`. ADRs point at them
  rather than duplicating them.

## Consequences

Reading path for a new contributor: README → VISION → the ADR index.
The archive is consulted only when a code comment or test points there.
