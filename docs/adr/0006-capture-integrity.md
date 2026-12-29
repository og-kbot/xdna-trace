# 0006 — Capture integrity: self-calibrating clock and capture locking

Date: features shipped v0.3.3 and v0.4.x (see CHANGELOG); ADR
recorded 2026-12-29. Status: accepted.

## Context

Two failure modes corrupted evidence before either was fixed. First,
ftrace's `[local]` clock drifts from CLOCK_MONOTONIC on long-uptime
boots, so correlate's wall-clock joins were silently off by ~2 s.
Second, concurrent captures each saved/restored tracepoint state,
and an interrupted capture left the system tracing (or stripped).

## Decision

1. Every capture is bracketed by `trace_marker` events carrying
   wall/mono clock pairs. Parsing computes the ftrace-vs-wall offset
   and drift per capture and reports both; correlate uses the
   per-capture offset, not an assumption.
2. Captures take an exclusive lock and refuse to run concurrently
   instead of corrupting each other's tracepoint save/restore.
   `recover` exists as an explicit, separately-run escape hatch
   (`--reset`, `--force`), never automatic.
3. Unknown tracepoints warn and are captured; only parser-required
   tracepoints hard-fail. The tool evolves with the kernel instead
   of breaking on every fmt change (the 7.3.9 mailbox fmt change is
   the standing example).

## Consequences

Wall-clock joins are trustworthy on long-uptime hosts; concurrent
runs fail fast with a named remedy. Both behaviors are fixture-tested.
