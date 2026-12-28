"""Lemonade journal adapter (M-A2 Task 2).

Parses lemond journald text lines like:

    Dec 05 18:36:40 host lemond[200101]: 2026-12-05 18:36:40.709 \
        [Info] (Server) POST /api/v1/chat/completions - Streaming
    Dec 05 18:36:43 host lemond[200101]: 2026-12-05 18:36:43.262 \
        [Info] (Server) Streaming completed - 200 OK

Verified facts: Info lines give request
start/end only — wall clock, ms precision, NO request ID, NO token
count. Request IDs are synthesized sequence numbers (req-1, req-2,
... in log order); the lemond PID comes from the log line.

Journal timestamps are local wall clock; spans come out in
CLOCK_REALTIME ns (parsed with the host's local zone — the same host
whose CLOCK_REALTIME the trace clock metadata sampled). Convert to
CLOCK_MONOTONIC via the trace's clock metadata before joining.
"""
import re
import sys
from datetime import datetime, timezone

from .. import jsonio
from ..spans import (
    MissingClockMetadata,
    RequestSpan,
    clock_from_trace,
    span_to_monotonic,
)

# Input bounds (documented in SECURITY.md); module-level aliases are
# inspectable/monkeypatchable by callers and tests.
MAX_JOURNAL_BYTES = jsonio.MAX_JOURNAL_BYTES
MAX_JOURNAL_LINE_CHARS = jsonio.MAX_JOURNAL_LINE_CHARS

LINE_RE = re.compile(
    r"^\S+\s+\S+\s+\S+\s+\S+\s+lemond\[(?P<pid>\d+)\]:\s+"
    r"(?P<date>\d{4}-\d{2}-\d{2})\s+(?P<time>\d{2}:\d{2}:\d{2}\.\d+)\s+"
    # subsystem tag is NOT fixed: POST lines log from (Server),
    # completion lines have been observed from (Process) on the same
    # server (found on-host 2026-12-27, qwen trial 3) — accept any tag.
    r"\[Info\]\s+\([^)]+\)\s+(?P<msg>.+?)\s*$"
)
START_SUFFIX = " - Streaming"
END_MSG = "Streaming completed - 200 OK"


_EPOCH = datetime(1970, 1, 1)


def _wall_ns(date, time):
    dt = datetime.strptime(f"{date} {time}", "%Y-%m-%d %H:%M:%S.%f")
    utc = dt.astimezone().astimezone(timezone.utc).replace(tzinfo=None)
    delta = utc - _EPOCH  # timedelta: exact integer microseconds
    return (
        (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds
    ) * 1000


def parse_journal(text):
    """Parse journal text into wall-clock RequestSpans (log order).

    Returns a list of RequestSpan whose start_ns/end_ns are
    CLOCK_REALTIME nanoseconds; request ids are req-1, req-2, ... and
    pid carries the lemond PID from the log line.
    """
    if len(text) > MAX_JOURNAL_BYTES:
        raise ValueError(
            f"journal too large (max {MAX_JOURNAL_BYTES} bytes)"
        )
    spans = []
    pending = None  # (start_ns, pid, label) awaiting a completion line
    for line in text.splitlines():
        if len(line) > MAX_JOURNAL_LINE_CHARS:
            raise ValueError(
                f"journal line too long (max {MAX_JOURNAL_LINE_CHARS} chars)"
            )
        m = LINE_RE.match(line)
        if not m:
            continue
        msg = m.group("msg")
        if msg.endswith(START_SUFFIX) and msg.startswith("POST "):
            if pending is not None:
                # C5: a failed request (non-200, disconnect) never logs
                # the completion line; the NEXT start closes it at the
                # new request's start with a warning, instead of
                # aborting the whole correlate.
                print(
                    "warning: journal request without a completion "
                    f"line dropped ('{pending[2]}') — a failed request "
                    "(client disconnect or non-200) leaves no "
                    "completion; span omitted",
                    file=sys.stderr,
                )
            pending = (
                _wall_ns(m.group("date"), m.group("time")),
                int(m.group("pid")),
                msg,
            )
        elif msg == END_MSG:
            if pending is None:
                continue  # completion for a request that started pre-slice
            start_ns, pid, label = pending
            spans.append(
                RequestSpan(
                    pid=pid,
                    start_ns=start_ns,
                    end_ns=_wall_ns(m.group("date"), m.group("time")),
                    request_id=f"req-{len(spans) + 1}",
                    label=label,
                )
            )
            pending = None
    if pending is not None:
        print(
            "warning: journal request without a completion line dropped "
            f"('{pending[2]}') — a failed request leaves no completion; "
            "span omitted",
            file=sys.stderr,
        )
    return spans


def journal_spans_monotonic(trace, journal_text):
    """Journal text -> CLOCK_MONOTONIC spans, joined via trace clock.

    Refuses (MissingClockMetadata) when the trace JSON has no clock
    metadata — the join never guesses an offset.
    """
    clock = clock_from_trace(trace)  # raises MissingClockMetadata
    return [span_to_monotonic(s, clock) for s in parse_journal(journal_text)]


