"""Offline tests for the M-A2 adapters (Task 2), against the paired
fixtures copied from npu-campaign/baseline (see FIXTURES-MA2.md there).

The baseline pair JSONs predate Task 1's clock metadata; the copies in
tests/fixtures/ carry the clock pair documented in MA2-FIXTURES.md:
    wall (CLOCK_REALTIME): 1796513800.703364925
    /proc/uptime:          80845.66 s
i.e. {"realtime_ns": 1796513800703364925, "monotonic_ns": 80845660000000}.
"""
import json
from datetime import datetime, timezone

import pytest

from xdna_trace import adapters
from xdna_trace.adapters import lemonade_journal, sse_workload
from xdna_trace.spans import MissingClockMetadata

FIX = "tests/fixtures"


def load_trace(name):
    with open(f"{FIX}/{name}") as fh:
        return json.load(fh)


JOURNAL_TEXT = open(f"{FIX}/ma2-lemond-journal.txt").read()

# ground truth from MA2-FIXTURES.md (wall, ms precision)
REQ1 = ("2026-12-05 18:36:40.709", "2026-12-05 18:36:43.262")
REQ2 = ("2026-12-05 18:36:51.477", "2026-12-05 18:36:53.993")
LEMOND_PID = 200101


def wall_ns(s):
    utc = datetime.strptime(s, "%Y-%m-%d %H:%M:%S.%f").astimezone().astimezone(timezone.utc).replace(tzinfo=None)
    d = utc - datetime(1970, 1, 1)
    return ((d.days * 86400 + d.seconds) * 1_000_000 + d.microseconds) * 1000


# --- journal adapter ----------------------------------------------------


def test_journal_parses_exact_fixture_spans():
    spans = lemonade_journal.parse_journal(JOURNAL_TEXT)
    assert [s.request_id for s in spans] == ["req-1", "req-2"]
    assert spans[0].pid == spans[1].pid == LEMOND_PID
    assert spans[0].tid == LEMOND_PID
    assert spans[0].start_ns == wall_ns(REQ1[0])
    assert spans[0].end_ns == wall_ns(REQ1[1])
    assert spans[1].start_ns == wall_ns(REQ2[0])
    assert spans[1].end_ns == wall_ns(REQ2[1])
    assert spans[0].label == "POST /api/v1/chat/completions - Streaming"
    # span duration ground truth: 2.553 s
    assert spans[0].duration_ns == 2_553_000_000


def test_journal_completion_without_start_is_ignored():
    spans = lemonade_journal.parse_journal(
        "Dec 05 18:36:43 host lemond[200101]: 2026-12-05 18:36:43.262 "
        "[Info] (Server) Streaming completed - 200 OK\n"
    )
    assert spans == []


def test_journal_unterminated_request_raises():
    with pytest.raises(ValueError, match="never completed"):
        lemonade_journal.parse_journal(
            "Dec 05 18:36:40 host lemond[200101]: 2026-12-05 18:36:40.709 "
            "[Info] (Server) POST /api/v1/chat/completions - Streaming\n"
        )


def test_journal_to_monotonic_via_trace_clock():
    trace = load_trace("ma2-pair1.json")
    spans = lemonade_journal.journal_spans_monotonic(trace, JOURNAL_TEXT)
    clock = trace["clock"]
    off = clock["realtime_ns"] - clock["monotonic_ns"]
    assert spans[0].start_ns == wall_ns(REQ1[0]) - off
    assert spans[0].end_ns == wall_ns(REQ1[1]) - off
    # request 1 in monotonic us lands inside pair1's event range
    evs = [e for e in trace["traceEvents"] if e.get("ph") == "i"]
    lo, hi = min(e["ts"] for e in evs), max(e["ts"] for e in evs)
    assert lo <= spans[0].end_ns / 1000 <= hi


def test_journal_refuses_join_without_clock_metadata():
    trace = load_trace("ma2-pair1.json")
    del trace["clock"]
    with pytest.raises(MissingClockMetadata, match="refusing to guess"):
        lemonade_journal.journal_spans_monotonic(trace, JOURNAL_TEXT)


# --- SSE sidecar adapter -------------------------------------------------


def test_sse_gen1_token_count_and_timeline():
    rec = sse_workload.parse_sse_file(f"{FIX}/ma2_gen1.jsonl")
    # no usage chunk in the fixture: fallback counts content chunks
    assert rec["from_usage"] is False
    assert rec["completion_tokens"] == len(rec["chunks"]) == 73
    assert rec["chunks"][0]["content"] == "Here"
    assert rec["chunks"][-1]["content"] == "."
    assert [c["index"] for c in rec["chunks"]] == list(range(73))


def test_sse_usage_chunk_is_authoritative():
    text = "\n".join(
        [
            'data: {"choices":[{"delta":{"content":"a"}}]}',
            'data: {"choices":[{"delta":{"content":"bb"}}]}',
            'data: {"choices":[{"delta":{}}],"usage":{"completion_tokens":42}}',
            "data: [DONE]",
        ]
    )
    rec = sse_workload.parse_sse(text)
    assert rec["completion_tokens"] == 42
    assert rec["from_usage"] is True
    assert len(rec["chunks"]) == 2


def test_sse_tok_per_s_against_journal_span():
    from xdna_trace.spans import RequestSpan

    rec = sse_workload.parse_sse_file(f"{FIX}/ma2_gen1.jsonl")
    span = lemonade_journal.parse_journal(JOURNAL_TEXT)[0]
    tps = sse_workload.tok_per_s(rec, span)
    assert tps == pytest.approx(73 / 2.553, rel=1e-6)
    assert sse_workload.tok_per_s(None, span) is None


# --- registry --------------------------------------------------------------


def test_registry_maps_names_to_callables():
    assert set(adapters.REGISTRY) == {"lemonade_journal", "sse_workload"}
    spans = adapters.REGISTRY["lemonade_journal"](f"{FIX}/ma2-lemond-journal.txt")
    assert spans[0].request_id == "req-1"
    rec = adapters.REGISTRY["sse_workload"](f"{FIX}/ma2_gen1.jsonl")
    assert rec["completion_tokens"] == 73
