# Writing a second adapter

The correlation join layer (`spans.py`) is protocol-neutral. The
Lemonade journal adapter (`adapters/lemonade_journal.py`) is the
first consumer; this document is the contract a second adapter must
satisfy. It is deliberately short — the whole protocol is three
types and one join rule.

## 1. Produce `RequestSpan`s

```python
from xdna_trace.spans import RequestSpan
RequestSpan(pid, tid, start_ns, end_ns, request_id, label)
```

- `start_ns`/`end_ns` are **CLOCK_REALTIME nanoseconds** (wall time);
  the join layer converts them to monotonic using the trace's clock
  metadata. `pid` is the serving process's pid (becomes the request
  lane's pid in Perfetto). `request_id` is synthesized by the adapter
  (req-1, req-2, ...); `label` is free-form.

## 2. Sources of wall time, and the TZ rule

Any adapter that derives spans from **naive local timestamps** (app
logs, journald output without explicit offsets) inherits the
silent-wrong-answer hazard: parsing them under a different timezone
than the one they were written in produces spans that are plausible
but wrong. xdna-trace's policy is **refuse, don't guess**:

- `record` embeds the capture host's UTC offset and zone identity in
  the trace: `clock.journal_tz_offset_s` and `clock.journal_tz_name`.
- `correlate` refuses (rc 1) when the running timezone's offset **at
  the recorded instant** differs — a DST-safe comparison. Never parse
  naive timestamps without anchoring them to that metadata.

If your source carries explicit offsets (ISO 8601 with Z or ±hh:mm),
convert to wall ns directly and none of this applies.

## 3. The join

`spans.join_spans(spans, events)` maps spans onto trace events by
**strict containment** (`start_ns <= ts <= end_ns`, monotonic ns).
Spans with zero contained events are reported (`event_count 0`),
never dropped. Events are the trace's `traceEvents` with `ts`
converted µs → ns (`ts * 1000`).

## 4. Metadata you must not bypass

`correlate` refuses to join traces lacking clock metadata — this is
the v0.3 precedent and now includes the v0.4.1 TZ fields. An adapter
must consume the clock dict via `spans.clock_from_trace(trace)`, not
re-implement conversion. If you need additional fields in the trace
(e.g. your runtime's own sidecar), add a new namespaced key — do not
repurpose existing ones.

## 5. Failure behavior

Follow the house rule: on malformed or ambiguous input, fail with a
one-line actionable error (rc 1), never a traceback, never a guess.
Known-ambiguous cases (e.g. interleaved concurrent requests in a
sequential-log parser) are refused, not silently mis-joined —
documenting the refusal is part of the adapter, not a defect.
