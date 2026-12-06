# Code Review Packet — xdna-trace v0.3.0

Review units ordered by risk × reviewer value. Per unit: purpose,
invariants the code claims to uphold (with file references), review
questions, and pre-disclosed findings (issues the author noticed
while assembling this packet — read those first, they save you time).

Total reviewable: ~1,240 src + ~1,160 test + 268 benchmark lines.
Time estimate for a careful pass: 3–5 hours.

---

## Unit 1 — capture safety (`record.py`, 256 + `tracepoints.py`, 73)

The only code that runs as root and mutates kernel state. Highest
blast radius; review first.

### Invariants claimed

- **I1.1** Tracepoint enable state is snapshotted *before* any enable
  and rewritten in a `finally` — on success, workload failure,
  SIGINT/SIGTERM, and trace-cmd failure (`record.py:207-210` save,
  `record.py:262-273` restore).
- **I1.2** Restore failures are loud: state file path printed, exit
  code forced to 3 (`record.py:245-258`).
- **I1.3** Capture uses `start → workload → stop → extract → reset`;
  never `trace-cmd record` + SIGINT (documented trace-cmd 3.4.0 bug,
  module docstring).
- **I1.4** `reset` is bare (no `-e`) — 3.4.0 rejects the flag;
  actual state restoration is our own restore, `reset` is belt-only
  (`record.py:239-241` comment).
- **I1.5** Clock pair sampled *before* tracing starts so the
  realtime↔monotonic offset covers the whole capture (`record.py:207`).
- **I1.6** Exit codes: 0 / 2 usage-no-root-drift / 3 trace-cmd /
  4 zero-events / 130 interrupted / N workload rc propagated
  (docstring, `record.py:15-22`).
- **I1.7** Tracepoint drift check runs *before* touching any state
  (`record.py:184`).

### Review questions

- Q1.1 Walk every path through `main()`'s nested try/finally
  (`record.py:200-274`): is there *any* path where the system is left
  tracing (state not restored, `stop`/`reset` not issued)?
- Q1.2 `_install_signal_handlers` raises `SignalExit` from a Python
  signal handler — what happens if SIGINT lands during `extract` or
  `report` (the `else` block)? Is the traceback acceptable?
- Q1.3 Does `_reexec_sudo` faithfully round-trip every CLI flag?
  (See pre-disclosed F1.)
- Q1.4 A workload command's own rc is propagated (I1.6) — but only
  when the export succeeded (`record.py:231-243`). Zero-events (4)
  wins over workload-rc. Is that precedence documented and sensible?

### Pre-disclosed findings

- **F1 (minor, flag-drop):** `_reexec_sudo` (`record.py:133-153`)
  hand-rebuilds the argv: `--duration`, `-o`, `--`, cmd. Any *new*
  record flag added later will be silently dropped on the sudo
  re-exec. A future fix is to forward `sys.argv` verbatim. Not wrong
  today; a trap tomorrow.
- **F2 (cosmetic):** SIGINT during the extract/report phase raises
  `SignalExit` outside the inner try → uncaught → traceback, exit 1
  (not 130), though `finally` still restores state (safety holds,
  polish doesn't).

---

## Unit 2 — parser (`parse.py`, 223)

Text parsing of `trace-cmd report` output. The fixture corpus anchors
its expected outputs; your job is to audit the *failure posture*.

### Invariants claimed

- **I2.1** Event-name policy is three-valued: handled names parsed;
  known-unhandled counted in stats; *unknown* names warn on stderr
  (first occurrence) and are counted — never silent
  (`parse.py:19-23`, `parse.py:95-108`).
- **I2.2** The comm regex is non-greedy up to the `-PID [CPU]` anchor
  so kernel comms (`<idle>-0`, `kworker/u64:4-200102`) match — the
  v0.1 prototype silently dropped these
  (`parse.py:33-39`, EVENT_RE with comment).
- **I2.3** `amdxdna_debug_point` is parsed as point events with phase
  labels, closing the v0.1 prefix-filter gap that dropped 2,575
  events (`parse.py:24-29`, DEBUG_POINT_RE).
- **I2.4** Lane mapping: userspace comm → real pid; IRQ → pid 0,
  tid = -(cpu+1); kworker → real tid (`parse.py:26-31`).

### Review questions

- Q2.1 A malformed line (EVENT_RE misses) is skipped silently
  (`parse.py:110-111` area). What lines reach that path — trace-cmd
  banners? Is *silent skip* the right posture for unparseable but
  event-shaped lines, given I2.1's "never silent" policy?
- Q2.2 JOB_RE and DEBUG_POINT_RE are tight. What does the kernel
  changing a field order do — exception, misparse, or skip?
  Cross-check with `tracepoints.probe`'s drift detection: does drift
  detection run at record-time only (I1.7)? Post-hoc report on an old
  trace: what happens?
- Q2.3 Fixture anchors (9,452 exported events on the seed) — verify
  one: parse the fixture with the real parser and diff the count
  against `tests/fixtures/FIXTURE-NOTES.md`.

---

## Unit 3 — the math (`report.py`, 246)

The numbers that end up in bug reports. Review with a calculator.

### Invariants claimed

- **I3.1** Jobs pair from `xdna_job` fence keys (`fence_ctx`,
  `fence_seqno`): start = "job run", end = "signaling fence"
  (`report.py:7-10`, `report.py:76-88`). debug_points never alter
  pairing (`report.py:14-16`).
- **I3.2** Aggregate busy = Σ(end−start)/window — may legitimately
  exceed 100% with concurrent lanes (`report.py:18-22`).
- **I3.3** Per-lane busy = *interval union*/window, always ≤100%
  (`_union_duration_us`, `report.py:42-53`). Fixture: lane 122.2%
  summed vs 63.2% unioned — both numbers are true; the union is the
  honest occupancy.
- **I3.4** Percentiles are nearest-rank (`_nearest_rank`,
  `report.py:36-39`).
- **I3.5** Trace window = last − first instant-event ts
  (`report.py:64-66`).

### Review questions

- Q3.1 `_union_duration_us` seeds with `min(intervals)` then iterates
  `sorted(intervals)` — walk the merge loop with an edge case where
  the first interval is not the min (can't happen post-sort? prove
  it) and with zero/negative-length intervals (end < run — possible
  from an out-of-order fence pair?).
- Q3.2 A fence with "run" but no "signaling fence" (crashed job) is
  dropped from pairs entirely — undercounting busy. Is drop-vs-count
  the right call, and is the drop visible anywhere in the output?
- Q3.3 Window from *instant events only* — job bars' durations don't
  extend the window. If the first event is a "run" at t=0 and its
  "signaling fence" is at t=0.005, the window includes both (both are
  instants) — confirm there is no case where a bar's end falls
  outside the window and busy is computed >100% for a *single* lane
  (which would mean the union math is wrong, not concurrency).
- Q3.4 Sanity-check the demo numbers by hand from the fixture:
  9,452 events → 857 bars → p50 16.3 ms.

---

## Unit 4 — the join (`correlate.py` 193 + `spans.py` 121 + `adapters.py`)

The flagship feature: request↔job causality. The invariants here are
the product's honesty claims.

### Invariants claimed

- **I4.1** Join is strict containment: `start_ns <= ts <= end_ns`
  (`spans.py:112`). No fudge factors to hit expected
  job counts.
- **I4.2** Missing clock metadata → refuse with an actionable error,
  never guess (`spans.py:clock_from_trace`, message names the fix).
- **I4.3** Wall↔monotonic conversion is a single sampled offset;
  `record` embeds the pair pre-tracing (I1.5) so the offset covers
  the capture (`spans.py:48-58`).
- **I4.4** Spans with zero joined events are *reported* (0 jobs),
  not dropped — honest non-coverage (`spans.py:82-91`).
- **I4.5** `per_request_stats` clamps job bars to the span before
  unioning (`correlate.py:48-55`) — a bar straddling the span
  boundary contributes only its inside fraction to lane-max.

### Review questions

- Q4.1 The clock is sampled once. NTP slew during a multi-minute
  capture introduces drift (typically <1 ms/hour). Is the offset's
  single-sample nature documented, and is error bounded anywhere?
- Q4.2 lemond journals carry no request ids — spans are synthesized
  `req-1, req-2, ...` in log order (`adapters.py`). Concurrent
  requests overlapping in the journal: what does the adapter do —
  intersecting spans? Correct union behavior?
- Q4.3 SSE sidecars map to spans by *index* (`correlate.py:186-196`).
  More sidecars than requests → warning + ignore; fewer → silent
  tail. Is the silent-tail case acceptable? (See F3.)
- Q4.4 `tid = 700000 + i` for request tracks (`correlate.py:110`) —
  collision with real tids is possible. Cosmetic-only (Perfetto
  track grouping) — confirm.
- Q4.5 `except Exception` around `clock_from_trace`
  (`correlate.py:141`) is broad. Justified (single known subclass)
  or lazy?

### Pre-disclosed findings

- **F3 (minor):** fewer SSE sidecars than requests → later requests
  just lack tok/s, no warning. Symmetric warning would be cheap.

---

## Unit 5 — surface (`cli.py` 128, `spans.py` models, `adapters.py`)

Thin plumbing; review last.

- Q5.1 Every subcommand's error path returns nonzero and prints to
  stderr — spot-check each.
- Q5.2 `report` with no arg globs `./xdna-trace-*.json` newest-first
  (`report.py` uses glob) — what happens with none? With an
  unreadable file?
- Q5.3 `probe` output vs `tracepoints.KNOWN_EVENTS` — is the schema
  print actually compared, or displayed?

---

## Unit 6 — tests & fixtures (selective, ~45 min)

Don't read line-by-line. Audit that assertions encode the spec:

- T6.1 `test_record.py` (334): the signal-during-capture test — does
  it actually exercise I1.1 (state restored after SIGINT), and via
  what mechanism (fake sysfs root)?
- T6.2 `test_parse.py`: does any test feed *malformed* lines and
  assert the failure posture (I2.1), or only happy-path fixtures?
- T6.3 `test_correlate.py` / `test_adapters.py`: is the
  zero-events-is-reported invariant (I4.4) tested? The
  missing-clock refusal (I4.2)?
- T6.4 `test_benchmarks.py` (139): offline — what exactly does it
  test, given the benchmark itself is live-only? (Tok/s math, not
  measurement — confirm.)
- T6.5 Fixture counts vs FIXTURE-NOTES.md: one spot-check (see Q2.3).

## Acceptance criteria for submission

After review, the repo is submittable if you're satisfied that:

1. No path in `record.py` leaves the system tracing (Q1.1) — this is
   the one genuinely load-bearing safety property.
2. Every number printed by `report`/`correlate` is either a
   documented honest quantity (union vs sum) or an error (Q3.x, Q4.1).
3. Silent failure modes audited: unknown events warn (I2.1), malformed
   lines skip (Q2.1 — decide if acceptable), dropped unpaired fences
   (Q3.2 — decide if visible enough).
4. Pre-disclosed F1–F3 triaged: fix now, fix in v0.4, or accept as
   documented.
