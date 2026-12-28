"""Offline tests for the adapters (Task 2), against the paired
fixtures copied from the campaign baseline.

The baseline pair JSONs predate Task 1's clock metadata; the copies in
tests/fixtures/ carry the clock pair:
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

# ground truth (wall, ms precision)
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


def test_journal_unterminated_request_dropped_with_warning(capsys):
    """C5: a failed request (client disconnect, non-200) never logs a
    completion; it is dropped with a warning, not fatal."""
    text = (
        "Dec 05 18:36:40 host lemond[200101]: 2026-12-05 18:36:40.709 "
        "[Info] (Server) POST /api/v1/chat/completions - Streaming\n"
    )
    spans = lemonade_journal.parse_journal(text)
    assert spans == []
    assert "without a completion" in capsys.readouterr().err


def test_journal_to_monotonic_via_trace_clock():
    trace = load_trace("ma2-pair1.json")
    spans = lemonade_journal.journal_spans_monotonic(trace, JOURNAL_TEXT)
    clock = trace["clock"]
    off = clock["realtime_ns"] - clock["monotonic_ns"]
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
    assert rec["completion_tokens"] == 73
    assert rec["from_usage"] is False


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




def test_sse_flm_usage_telemetry_parsed_and_absent_keys_omitted():
    text = "\n".join([
        'data: {"choices":[{"delta":{"content":"a"}}]}',
        'data: {"choices":[{"delta":{}}],"usage":'
        '{"prompt_tokens":10,"completion_tokens":12,"decoding_duration":0.5,'
        '"prefill_duration_ttft":0.125}}',
        "data: [DONE]",
    ])
    rec = sse_workload.parse_sse(text)
    assert rec["completion_tokens"] == 12
    assert rec["prompt_tokens"] == 10
    assert rec["decode_duration_s"] == pytest.approx(0.5)
    assert rec["prefill_duration_s"] == pytest.approx(0.125)
    assert rec["from_usage"] is True
    plain = sse_workload.parse_sse(
        'data: {"choices":[{"delta":{"content":"a"}}]}\n')
    assert plain["completion_tokens"] == 1
    for key in ("prompt_tokens", "decode_duration_s", "prefill_duration_s"):
        assert key not in plain


@pytest.mark.parametrize("usage,fragment", [
    ({"decoding_duration": 0}, "decoding_duration"),
    ({"decoding_duration": -1}, "decoding_duration"),
    ({"decoding_duration": "fast"}, "decoding_duration"),
    ({"decoding_duration": True}, "decoding_duration"),
    ({"prefill_duration_ttft": 0}, "prefill_duration_ttft"),
    ({"prefill_duration_ttft": None, "decoding_duration": 0.2}, ""),
    ({"prompt_tokens": "10"}, "prompt_tokens"),
    ({"prompt_tokens": -1}, "prompt_tokens"),
    ({"prompt_tokens": True}, "prompt_tokens"),
])
def test_sse_flm_telemetry_hostile_values(usage, fragment):
    import json as _json
    text = ("data: " + _json.dumps({"usage": usage}) + "\ndata: [DONE]\n")
    if not fragment:
        rec = sse_workload.parse_sse(text)
        assert rec["decode_duration_s"] == pytest.approx(0.2)
        assert "prefill_duration_s" not in rec
        return
    with pytest.raises(ValueError, match=fragment):
        sse_workload.parse_sse(text)


def test_sse_non_object_json_refused():
    """B-04: `data: [1]` must raise a one-line ValueError, not crash
    correlate with an AttributeError traceback."""
    import pytest
    with pytest.raises(ValueError, match="non-object JSON"):
        import xdna_trace.adapters.sse_workload as sse
        sse.parse_sse('data: [1]\n\ndata: [DONE]\n')


def test_sse_wrong_type_tokens_refused():
    import pytest
    import xdna_trace.adapters.sse_workload as sse
    with pytest.raises(ValueError, match="must be an int"):
        sse.parse_sse(
            'data: {"usage":{"completion_tokens":"abc"}}\ndata: [DONE]\n')


# --- Phase 3: hostile SSE/journal boundaries ----------------------------

def test_sse_line_cap_and_deep_payload(tmp_path, monkeypatch):
    from xdna_trace.adapters import sse_workload as sse
    monkeypatch.setattr(sse, "MAX_SSE_LINE_CHARS", 10)
    with pytest.raises(ValueError, match="line too long"):
        sse.parse_sse('data: {"choices":[]}\n')
    monkeypatch.setattr(sse, "MAX_SSE_LINE_CHARS", 1024 * 1024)
    with pytest.raises(ValueError, match="SSE sidecar"):
        sse.parse_sse("data: " + "[" * 5000 + "]" * 5000 + "\n")
    def boom(*a, **k):
        raise RecursionError("maximum recursion depth exceeded")
    with monkeypatch.context() as m:
        m.setattr(sse.jsonio, "loads_strict", boom)
        with pytest.raises(ValueError, match="bad JSON line"):
            sse.parse_sse('data: {}\n')


def test_sse_file_cap_and_nan(tmp_path, monkeypatch):
    from xdna_trace.adapters import sse_workload as sse
    p = tmp_path / "sse.jsonl"
    p.write_text('data: {"usage":{"completion_tokens":NaN}}\n')
    with pytest.raises(ValueError, match="non-standard JSON constant"):
        sse.parse_sse_file(p)
    monkeypatch.setattr(sse, "MAX_SSE_BYTES", 10)
    with pytest.raises(ValueError, match="too large"):
        sse.parse_sse_file(p)


def test_journal_line_and_size_caps(monkeypatch):
    from xdna_trace.adapters import lemonade_journal as journal
    monkeypatch.setattr(journal, "MAX_JOURNAL_LINE_CHARS", 20)
    with pytest.raises(ValueError, match="line too long"):
        journal.parse_journal(JOURNAL_TEXT)
    monkeypatch.setattr(journal, "MAX_JOURNAL_LINE_CHARS", 64 * 1024)
    monkeypatch.setattr(journal, "MAX_JOURNAL_BYTES", 10)
    with pytest.raises(ValueError, match="too large"):
        journal.parse_journal(JOURNAL_TEXT)


def test_sse_rejects_overflowing_json_number():
    from xdna_trace.adapters import sse_workload as sse
    with pytest.raises(ValueError, match="non-finite JSON number"):
        sse.parse_sse('data: {"usage":{"completion_tokens":1e999}}\n')


def test_jsonio_loads_strict_rejects_nonfinite_numbers():
    from xdna_trace import jsonio
    for text in ("1e999", "-1e999", '{"x": 1e309}'):
        with pytest.raises(ValueError, match="non-finite JSON number"):
            jsonio.loads_strict(text)
    assert jsonio.loads_strict('{"x": 1.5, "y": 1e300}') == {
        "x": 1.5, "y": 1e300
    }


def test_jsonio_dumps_strict_rejects_nonfinite():
    from xdna_trace import jsonio
    with pytest.raises(ValueError):
        jsonio.dumps_strict({"x": float("inf")})


def test_journal_completion_from_process_tag_parses():
    """Found on-host 2026-12-27 (qwen trial 3): completion lines can log
    from a different subsystem tag than the POST line. The span must
    close regardless of the tag (CAND-2 trials were blocked by this)."""
    text = (
        "Dec 27 21:12:11 host lemond[1963784]: 2026-12-27 21:12:11.922 "
        "[Info] (Server) POST /api/v1/chat/completions - Streaming\n"
        "Dec 27 21:12:20 host lemond[1963784]: 2026-12-27 21:12:20.694 "
        "[Info] (Process) Streaming completed - 200 OK\n"
    )
    spans = lemonade_journal.parse_journal(text)
    assert len(spans) == 1
    assert spans[0].duration_ns == 8_772_000_000
    assert spans[0].label == "POST /api/v1/chat/completions - Streaming"
