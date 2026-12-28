"""Request-span model and the trace-event join layer.

A `RequestSpan` is a protocol-neutral wall-clock window attributed to
one logical request (pid of the serving process, synthesized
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
import math
import time


def nearest_rank(sorted_vals, pct):
    """Nearest-rank percentile over a pre-sorted ascending list.

    ONE shared definition: report latency and the frame clock stats
    (power.py) both use this — never a forked percentile.
    """
    if not sorted_vals:
        return None
    rank = max(1, math.ceil(pct / 100.0 * len(sorted_vals)))
    return sorted_vals[rank - 1]


@dataclass(frozen=True)
class RequestSpan:
    pid: int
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


_REQUIRED_CLOCK_FIELDS = ("realtime_ns", "monotonic_ns")
_OPTIONAL_NUMERIC_CLOCK_FIELDS = ("journal_tz_offset_s", "drift_ns")


def is_finite_number(value):
    """True for a finite int/float; bool is explicitly NOT numeric."""
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    return False


def validate_clock_fields(clock, *, require_core=True):
    """Validate clock metadata field types; return clock unchanged.

    Raises MissingClockMetadata (a ValueError) with a clean message on
    wrong types, bools, numeric strings, NaN/Inf, or missing required
    fields. Callers never see a TypeError from clock arithmetic.
    """
    if not isinstance(clock, dict):
        raise MissingClockMetadata(
            "trace clock metadata is not an object; refusing to guess"
        )
    if require_core:
        for field in _REQUIRED_CLOCK_FIELDS:
            if field not in clock:
                raise MissingClockMetadata(
                    "trace JSON has no clock metadata "
                    '({"clock": {"realtime_ns": ..., "monotonic_ns": ...}}); '
                    "it predates xdna-trace 0.3 — re-record the trace to "
                    "correlate it with request spans; refusing to guess"
                )
    for field in _REQUIRED_CLOCK_FIELDS + _OPTIONAL_NUMERIC_CLOCK_FIELDS:
        if field in clock and not is_finite_number(clock[field]):
            raise MissingClockMetadata(
                f"trace clock metadata field {field!r} must be a finite "
                f"number, got {clock[field]!r}; refusing to guess"
            )
    if "offset_source" in clock and not isinstance(
        clock["offset_source"], str
    ):
        raise MissingClockMetadata(
            "trace clock metadata field 'offset_source' must be a string"
        )
    if "journal_tz_name" in clock:
        tz_name = clock["journal_tz_name"]
        if not (
            isinstance(tz_name, list)
            and all(isinstance(item, str) for item in tz_name)
        ):
            raise MissingClockMetadata(
                "trace clock metadata field 'journal_tz_name' must be a "
                "list of strings"
            )
    return clock


def clock_offset_ns(clock):
    validate_clock_fields(clock)
    return clock["realtime_ns"] - clock["monotonic_ns"]


def wall_to_monotonic_ns(wall_ns, clock):
    """CLOCK_REALTIME ns -> CLOCK_MONOTONIC ns via the sampled offset."""
    if not is_finite_number(wall_ns):
        raise ValueError(
            f"wall-clock timestamp must be a finite number, got {wall_ns!r}"
        )
    return wall_ns - clock_offset_ns(clock)



def clock_from_trace(trace):
    """Extract the clock metadata dict from a trace JSON, or refuse.

    Raises MissingClockMetadata with an actionable message when the
    trace was recorded before clock metadata existed or carries
    malformed/non-finite clock fields.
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
    return validate_clock_fields(clock)


def span_to_monotonic(span, clock):
    """Return a copy of `span` with start/end converted wall->monotonic."""
    return RequestSpan(
        pid=span.pid,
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
