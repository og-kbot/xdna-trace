"""Request-span model and the trace-event join layer (SPEC M-A2).

A `RequestSpan` is a protocol-neutral wall-clock window attributed to
one logical request (pid/tid of the serving process, synthesized
request id, free-form label). The join rule is strict containment:

    start_ns <= event.ts <= end_ns

where event timestamps are CLOCK_MONOTONIC nanoseconds — the same
clock as kernel trace timestamps. Wall-clock spans (e.g. from a
journal) are converted via a sampled realtime<->monotonic offset
embedded in the trace JSON by `record` ({"clock": {"realtime_ns":
..., "monotonic_ns": ...}}).

If that metadata is absent (traces from xdna-trace < 0.3), the join
is refused with a clear error — never guessed.
"""
from dataclasses import dataclass
import time


@dataclass(frozen=True)
class RequestSpan:
    pid: int
    tid: int
    start_ns: int  # CLOCK_MONOTONIC ns (or wall ns pre-conversion)
    end_ns: int
    request_id: str
    label: str = ""

    @property
    def duration_ns(self):
        return self.end_ns - self.start_ns


class MissingClockMetadata(ValueError):
    """Trace JSON predates clock metadata; the join must not guess."""


def sample_clock():
    """Capture a realtime/monotonic clock pair (call at capture start).

    Returned dict is embedded verbatim into the trace JSON by record.
    """
    return {
        "realtime_ns": time.time_ns(),
        "monotonic_ns": time.clock_gettime_ns(time.CLOCK_MONOTONIC),
    }


def clock_offset_ns(clock):
    return clock["realtime_ns"] - clock["monotonic_ns"]


def wall_to_monotonic_ns(wall_ns, clock):
    """CLOCK_REALTIME ns -> CLOCK_MONOTONIC ns via the sampled offset."""
    return wall_ns - clock_offset_ns(clock)


def monotonic_to_wall_ns(mono_ns, clock):
    """CLOCK_MONOTONIC ns -> CLOCK_REALTIME ns (inverse of the above)."""
    return mono_ns + clock_offset_ns(clock)


def clock_from_trace(trace):
    """Extract the clock metadata dict from a trace JSON, or refuse.

    Raises MissingClockMetadata with an actionable message when the
    trace was recorded before clock metadata existed.
    """
    clock = trace.get("clock") if isinstance(trace, dict) else None
    if (
        not isinstance(clock, dict)
        or "realtime_ns" not in clock
        or "monotonic_ns" not in clock
    ):
        raise MissingClockMetadata(
            "trace JSON has no clock metadata "
            '({"clock": {"realtime_ns": ..., "monotonic_ns": ...}}); '
            "it predates xdna-trace 0.3 — re-record the trace to "
            "correlate it with request spans; refusing to guess"
        )
    return clock


def span_to_monotonic(span, clock):
    """Return a copy of `span` with start/end converted wall->monotonic."""
    return RequestSpan(
        pid=span.pid,
        tid=span.tid,
        start_ns=wall_to_monotonic_ns(span.start_ns, clock),
        end_ns=wall_to_monotonic_ns(span.end_ns, clock),
        request_id=span.request_id,
        label=span.label,
    )


def join_spans(spans, events):
    """Map spans onto trace events by strict containment.

    `events` are trace-event dicts whose "ts" is CLOCK_MONOTONIC
    NANOSECONDS (Chrome Trace JSON uses microseconds — convert with
    ts * 1000 before calling).

    Returns a list of {"span", "events", "event_count"} entries, one
    per input span, in input order. Spans with zero events are
    reported (event_count 0), never dropped.
    """
    out = []
    for span in spans:
        inside = [
            e for e in events if span.start_ns <= e["ts"] <= span.end_ns
        ]
        out.append(
            {
                "span": span,
                "events": inside,
                "event_count": len(inside),
            }
        )
    return out
