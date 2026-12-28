"""Offline tests for `xdna-trace correlate` + report integration
(M-A2 Task 3), against the paired fixtures (see tests/test_adapters.py
header for the clock-metadata augmentation note).

Deviation from the task brief, documented deliberately: strict
containment (start_ns <= ts <= end_ns) with the fixtures' documented
clock pair gives 36 in-span job bars for pair1/req-1, not 54. The
pair1 trace's first event sits 2.26 s after the request start and its
last 18 job bars land within ~0.16 s after "Streaming completed" —
the trace covers only the decode tail of the request. 54 is the
trace's TOTAL job-bar count; strict containment is kept as the honest
per-request attribution.
"""
import json

import pytest

import sys

from xdna_trace import correlate, report
from xdna_trace.cli import build_parser

FIX = "tests/fixtures"

# containment ground truth derived from the fixtures' clock pair
PAIR1_REQ1_JOBS = 36
PAIR2_REQ2_JOBS = 31
PAIR1_TOTAL_BARS = 54
PAIR1_DEBUG_POINTS = 163


def run_correlate(trace, journal, out, sse=(), extra=()):
    argv = ["correlate", trace, "--journal", journal]
    for s in sse:
        argv += ["--sse", s]
    argv += ["-o", str(out)] + list(extra)
    args = build_parser().parse_args(argv)
    return correlate.main(args)


def load(path):
    with open(path) as fh:
        return json.load(fh)


def test_merged_json_structure(tmp_path):
    out = tmp_path / "merged.json"
    rc = run_correlate(
        f"{FIX}/ma2-pair1.json",
        f"{FIX}/ma2-lemond-journal.txt",
        out=out,
        sse=[f"{FIX}/ma2_gen1.jsonl"],
    )
    assert rc == 0
    merged = load(out)
    orig = load(f"{FIX}/ma2-pair1.json")

    # requests lane present: one duration bar per request, one track each
    reqs = [e for e in merged["traceEvents"] if e.get("cat") == "requests"]
    assert [r["name"] for r in reqs] == ["req-1", "req-2"]
    assert all(r["ph"] == "X" and r["pid"] == 200101 for r in reqs)
    assert len({r["tid"] for r in reqs}) == 2  # one track per request
    # spans ordered and equal to journal ground truth (2.553 s / 2.516 s)
    assert reqs[0]["ts"] <= reqs[1]["ts"]
    assert reqs[0]["dur"] == pytest.approx(2_553_000.0)
    assert reqs[1]["dur"] == pytest.approx(2_516_000.0)
    # lane label metadata
    meta = [e for e in merged["traceEvents"] if e.get("ph") == "M"]
    assert any(
        m["pid"] == 200101 and m["args"]["name"] == "lemond-requests" for m in meta
    )
    # job bars and debug_point events unchanged
    bars = [e for e in merged["traceEvents"] if e.get("ph") == "X" and e.get("name") == "NPU job"]
    assert len(bars) == PAIR1_TOTAL_BARS
    assert bars == [e for e in orig["traceEvents"] if e.get("ph") == "X" and e.get("name") == "NPU job"]
    dps = [e for e in merged["traceEvents"] if e.get("name") == "amdxdna_debug_point"]
    assert len(dps) == PAIR1_DEBUG_POINTS
    # flm-real debug_point lane events kept
    assert any(e["args"].get("phase") == "job received" for e in dps)
    # correlation section
    requests = merged["correlation"]["requests"]
    assert [r["request_id"] for r in requests] == ["req-1", "req-2"]
    assert requests[0]["completion_tokens"] == 73
    assert requests[0]["tok_per_s"] == pytest.approx(73 / 2.553, rel=1e-6)


def test_correlate_passes_flm_usage_telemetry_through(tmp_path):
    sse1 = tmp_path / "telemetry.jsonl"
    sse1.write_text(
        'data: {"choices":[{"delta":{"content":"hi"}}]}\n'
        'data: {"choices":[{"delta":{}}],"usage":'
        '{"prompt_tokens":17,"completion_tokens":9,'
        '"decoding_duration":0.75,"prefill_duration_ttft":0.125}}\n'
        'data: [DONE]\n'
    )
    sse2 = tmp_path / "plain.jsonl"
    sse2.write_text(
        'data: {"choices":[{"delta":{"content":"x"}}]}\n'
        'data: [DONE]\n'
    )
    out = tmp_path / "merged.json"
    rc = run_correlate(
        f"{FIX}/ma2-pair1.json",
        f"{FIX}/ma2-lemond-journal.txt",
        out=out,
        sse=[str(sse1), str(sse2)],
    )
    assert rc == 0
    reqs = load(out)["correlation"]["requests"]
    r1, r2 = reqs
    assert r1["completion_tokens"] == 9
    assert r1["prompt_tokens"] == 17
    assert r1["decode_duration_s"] == pytest.approx(0.75)
    assert r1["prefill_duration_s"] == pytest.approx(0.125)
    assert r2["completion_tokens"] == 1
    for key in ("prompt_tokens", "decode_duration_s", "prefill_duration_s"):
        assert key not in r2


def test_correlate_rejects_invalid_flm_telemetry(tmp_path, capsys):
    bad = tmp_path / "bad-telemetry.jsonl"
    bad.write_text(
        'data: {"choices":[],"usage":{"completion_tokens":2,'
        '"decoding_duration":0}}\n'
    )
    out = tmp_path / "merged.json"
    rc = run_correlate(
        f"{FIX}/ma2-pair1.json", f"{FIX}/ma2-lemond-journal.txt",
        out=out, sse=[str(bad)],
    )
    assert rc == 1
    err = capsys.readouterr().err
    assert "decoding_duration" in err
    assert "Traceback" not in err


def test_per_request_job_counts_match_containment(tmp_path):
    out = tmp_path / "merged.json"
    rc = run_correlate(
        f"{FIX}/ma2-pair1.json", f"{FIX}/ma2-lemond-journal.txt", out=out
    )
    assert rc == 0
    requests = load(out)["correlation"]["requests"]
    assert requests[0]["jobs"] == PAIR1_REQ1_JOBS
    assert requests[1]["jobs"] == 0  # pair1 trace lies outside req-2


def test_pair2_request_correlation(tmp_path):
    out = tmp_path / "merged.json"
    rc = run_correlate(
        f"{FIX}/ma2-pair2.json",
        f"{FIX}/ma2-lemond-journal.txt",
        out=out,
        sse=[f"{FIX}/ma2_gen2.jsonl"],
    )
    assert rc == 0
    requests = load(out)["correlation"]["requests"]
    assert requests[1]["jobs"] == PAIR2_REQ2_JOBS
    assert requests[0]["jobs"] == 0


def test_summary_table_toks_formatting(capsys, tmp_path):
    out = tmp_path / "merged.json"
    rc = run_correlate(
        f"{FIX}/ma2-pair1.json",
        f"{FIX}/ma2-lemond-journal.txt",
        out=out,
        sse=[f"{FIX}/ma2_gen1.jsonl"],
    )
    assert rc == 0
    lines = capsys.readouterr().out.splitlines()
    req1 = lines[0]
    # req-1  2.55 s  36 jobs  8.1% lane-max  28.6 tok/s  p50 16.1 ms
    assert req1.startswith("req-1  2.55 s  36 jobs  ")
    assert "lane-max" in req1
    assert "28.6 tok/s" in req1
    assert "p50 16.1 ms" in req1
    # no SSE sidecar -> no tok/s column
    rc = run_correlate(
        f"{FIX}/ma2-pair1.json", f"{FIX}/ma2-lemond-journal.txt", out=out
    )
    assert rc == 0
    req1 = capsys.readouterr().out.splitlines()[0]
    assert "tok/s" not in req1


def test_refuses_join_without_clock_metadata(tmp_path, capsys):
    trace = load(f"{FIX}/ma2-pair1.json")
    del trace["clock"]
    bare = tmp_path / "bare.json"
    bare.write_text(json.dumps(trace))
    rc = run_correlate(str(bare), f"{FIX}/ma2-lemond-journal.txt", out=tmp_path / "m.json")
    assert rc == 1
    assert "refusing to guess" in capsys.readouterr().err


def test_report_correlated_sections(capsys, tmp_path):
    out = tmp_path / "merged.json"
    rc = run_correlate(
        f"{FIX}/ma2-pair1.json",
        f"{FIX}/ma2-lemond-journal.txt",
        out=out,
        sse=[f"{FIX}/ma2_gen1.jsonl"],
    )
    assert rc == 0
    args = build_parser().parse_args(
        ["report", f"{FIX}/ma2-pair1.json", "--correlated", str(out)]
    )
    capsys.readouterr()
    assert report.main(args) == 0
    outtext = capsys.readouterr().out
    assert "Requests (correlated):" in outtext
    assert "req-1  2.55 s  36 jobs" in outtext
    assert "28.6 tok/s  (73 tokens)" in outtext
    # trace stats and request sections coexist
    assert "NPU busy:" in outtext


def test_report_correlated_requires_correlation_section(tmp_path, capsys):
    args = build_parser().parse_args(
        ["report", f"{FIX}/ma2-pair1.json", "--correlated", f"{FIX}/ma2-pair1.json"]
    )
    assert report.main(args) == 1
    assert "no correlation section" in capsys.readouterr().err


def test_malformed_trace_graceful_exit(tmp_path, monkeypatch, capsys):
    """Not-an-xdna-trace JSON -> exit 1 with a message, no traceback."""
    from xdna_trace import correlate
    from xdna_trace.cli import build_parser
    bad = tmp_path / "bad.json"
    bad.write_text('{"nope": 1}')
    args = build_parser().parse_args(
        ["correlate", str(bad), "--journal", str(tmp_path / "j.txt")])
    (tmp_path / "j.txt").write_text("")
    rc = correlate.main(args)
    assert rc == 1
    assert "not an xdna-trace JSON trace" in capsys.readouterr().err


# --- v0.4.1 fresh-eyes regression contract ---------------------------------


def test_refuses_tz_mismatch(tmp_path, monkeypatch, capsys):
    """F-01: process TZ offset != recording host offset -> rc 1, refuse."""
    import time

    out = tmp_path / "m.json"
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    try:
        rc = run_correlate(
            f"{FIX}/ma2-pair1.json",
            f"{FIX}/ma2-lemond-journal.txt",
            out=out,
        )
    finally:
        time.tzset()  # conftest restores TZ env; re-apply its offset
    assert rc == 1
    assert not out.exists()
    assert "UTC offset" in capsys.readouterr().err


def test_refuses_missing_tz_metadata(tmp_path, capsys):
    """F-01: trace recorded pre-0.4.1 (no journal_tz_offset_s) -> rc 1."""
    import json as _json

    trace = _json.load(open(f"{FIX}/ma2-pair1.json"))
    del trace["clock"]["journal_tz_offset_s"]
    stripped = tmp_path / "old.json"
    _json.dump(trace, open(stripped, "w"), separators=(",", ":"))
    out = tmp_path / "m.json"
    rc = run_correlate(str(stripped), f"{FIX}/ma2-lemond-journal.txt", out=out)
    assert rc == 1
    assert "journal_tz_offset_s" in capsys.readouterr().err


def test_empty_journal_warns_not_silent(tmp_path, capsys):
    """F-05: zero request spans -> loud warning, not a silent rc 0."""
    empty = tmp_path / "empty.txt"
    empty.write_text("")
    out = tmp_path / "m.json"
    rc = run_correlate(f"{FIX}/ma2-pair1.json", str(empty), out=out)
    assert rc == 0
    assert "0 request spans" in capsys.readouterr().err


def _tz(tmp_trace, tz_offset, zone, instant_s):
    """Rewrite a fixture's clock with a chosen TZ offset + instant."""
    import json as _json

    trace = _json.load(open(f"{FIX}/ma2-pair1.json"))
    trace["clock"]["journal_tz_offset_s"] = tz_offset
    trace["clock"]["journal_tz_name"] = zone
    # keep the realtime<->monotonic pair consistent with the instant
    old = trace["clock"]
    old["realtime_ns"] = int(instant_s * 1e9) + (
        old["realtime_ns"] - old["monotonic_ns"]
    )
    return trace


DST_TZ = "EST5EDT,M3.2.0/2,M11.1.0/2"  # US Eastern with DST rules


def test_tz_passes_across_dst_boundary(tmp_path):
    """F-01 DST-safety: recorded in July under EDT (-4h), correlated in
    a DST-observing TZ in December (now EST) must PASS — offsets are
    compared at the recorded instant, not at correlate time."""
    import datetime

    july = datetime.datetime(2026, 7, 15, 12, 0, 0, tzinfo=datetime.timezone.utc).timestamp()
    trace = _tz(tmp_path / "t.json", -14400, ["EST", "EDT"], july)
    import json as _json

    path = tmp_path / "t.json"
    _json.dump(trace, open(path, "w"), separators=(",", ":"))
    out = tmp_path / "m.json"

    import os
    import time

    old = os.environ.get("TZ")
    os.environ["TZ"] = DST_TZ
    time.tzset()
    try:
        rc = run_correlate(str(path), f"{FIX}/ma2-lemond-journal.txt", out=out)
    finally:
        if old is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old
        time.tzset()
    assert rc == 0


def test_tz_refuses_different_zone_same_season(tmp_path, capsys):
    """Recorded offset at the instant differs from the running zone's
    offset at that instant -> refuse, naming the recording zone."""
    import datetime

    july = datetime.datetime(2026, 7, 15, 12, 0, 0, tzinfo=datetime.timezone.utc).timestamp()
    trace = _tz(tmp_path / "t.json", -18000, ["EST", "EDT"], july)
    import json as _json

    path = tmp_path / "t.json"
    _json.dump(trace, open(path, "w"), separators=(",", ":"))
    out = tmp_path / "m.json"

    import os
    import time

    old = os.environ.get("TZ")
    os.environ["TZ"] = DST_TZ
    time.tzset()
    try:
        rc = run_correlate(str(path), f"{FIX}/ma2-lemond-journal.txt", out=out)
    finally:
        if old is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old
        time.tzset()
    assert rc == 1
    assert "recording host zone" in capsys.readouterr().err


def test_unbalanced_journal_warns_and_continues(tmp_path, capsys):
    """C5: a failed request (no completion line) is dropped with a
    warning naming the cause — not fatal to the whole correlate."""
    j = tmp_path / "j.txt"
    j.write_text(
        "Dec 05 18:36:40 host lemond[1]: 2026-12-05 18:36:40.000 [Info] "
        "(Server) POST /api/v1/chat/completions - Streaming\n"
        "Dec 05 18:36:42 host lemond[1]: 2026-12-05 18:36:42.000 [Info] "
        "(Server) POST /api/v1/chat/completions - Streaming\n")
    out = tmp_path / "m.json"
    argv = ["correlate", f"{FIX}/ma2-pair1.json", "--journal", str(j),
            "-o", str(out)]
    args = build_parser().parse_args(argv)
    rc = correlate.main(args)
    assert rc == 0
    err = capsys.readouterr().err
    assert "without a completion" in err
    assert "Traceback" not in err


def test_zero_jobs_with_tps_warns(tmp_path, capsys):
    """fresh-eyes F3: tok/s with 0 jobs is physically incoherent for a
    wrapped workload — warn so positional misalignment isn't silent.
    Fixture req-2 has 0 jobs in its span, so attributing SSE tokens
    to it exercises the warning path for real."""
    # two sidecars: req-1 (has jobs), req-2 (0 jobs in its span)
    s1 = tmp_path / "a.jsonl"
    s1.write_text('data: {"choices":[{"delta":{"content":"x"}}]}\n\n'
                  "data: [DONE]\n")
    s2 = tmp_path / "b.jsonl"
    s2.write_text(s1.read_text())
    out = tmp_path / "m.json"
    argv = ["correlate", f"{FIX}/ma2-pair1.json", "--journal",
            f"{FIX}/ma2-lemond-journal.txt", "--sse", str(s1),
            "--sse", str(s2), "-o", str(out)]
    rc = correlate.main(build_parser().parse_args(argv))
    assert rc == 0
    merged = json.load(open(out))
    r2 = next(r for r in merged["correlation"]["requests"]
              if r["request_id"] == "req-2")
    assert r2["jobs"] == 0 and "tok_per_s" in r2
    assert "0 NPU jobs" in capsys.readouterr().err


# --- Phase 3: hostile input boundaries -----------------------------------

def test_correlate_deeply_nested_json_clean_error(tmp_path, capsys):
    deep = tmp_path / "deep.json"
    deep.write_text("[" * 5000 + "]" * 5000)
    journal = tmp_path / "j.txt"
    journal.write_text("")
    argv = ["correlate", str(deep), "--journal", str(journal),
            "-o", str(tmp_path / "m.json")]
    rc = correlate.main(build_parser().parse_args(argv))
    assert rc == 1
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert "error:" in err


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
def test_correlate_rejects_nonstandard_json_constants(tmp_path, capsys, literal):
    bad = tmp_path / "bad.json"
    bad.write_text(
        '{"traceEvents":[],"clock":{"realtime_ns":'
        + literal + ',"monotonic_ns":1}}'
    )
    journal = tmp_path / "j.txt"
    journal.write_text("")
    argv = ["correlate", str(bad), "--journal", str(journal),
            "-o", str(tmp_path / "m.json")]
    rc = correlate.main(build_parser().parse_args(argv))
    assert rc == 1
    err = capsys.readouterr().err
    assert "non-standard JSON constant" in err
    assert "Traceback" not in err


@pytest.mark.parametrize("field,value", [
    ("realtime_ns", "123"),
    ("monotonic_ns", True),
    ("journal_tz_offset_s", "UTC"),
    ("drift_ns", False),
])
def test_correlate_rejects_bad_clock_types_cleanly(
        tmp_path, capsys, field, value):
    import json as _json
    trace = _json.load(open(f"{FIX}/ma2-pair1.json"))
    trace["clock"][field] = value
    bad = tmp_path / "bad-clock.json"
    bad.write_text(_json.dumps(trace))
    out = tmp_path / "m.json"
    rc = run_correlate(str(bad), f"{FIX}/ma2-lemond-journal.txt", out=out)
    assert rc == 1
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert "finite number" in err or "must be" in err


def test_correlate_rejects_oversized_input(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(correlate, "MAX_JSON_BYTES", 100)
    out = tmp_path / "m.json"
    rc = run_correlate(
        f"{FIX}/ma2-pair1.json", f"{FIX}/ma2-lemond-journal.txt", out=out
    )
    assert rc == 1
    err = capsys.readouterr().err
    assert "too large" in err
    assert "Traceback" not in err


def test_correlate_output_allow_nan_false_clean_error(
        tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        correlate, "build_merged",
        lambda *a, **k: {"bad": float("nan")},
    )
    out = tmp_path / "m.json"
    rc = run_correlate(
        f"{FIX}/ma2-pair1.json", f"{FIX}/ma2-lemond-journal.txt", out=out
    )
    assert rc == 1
    err = capsys.readouterr().err
    assert "cannot write" in err
    assert "Traceback" not in err
    assert not out.exists()


def test_correlate_malformed_sse_chunk_clean_error(tmp_path, capsys):
    bad_sse = tmp_path / "bad.jsonl"
    bad_sse.write_text("data: {not json}\n")
    out = tmp_path / "m.json"
    rc = run_correlate(
        f"{FIX}/ma2-pair1.json", f"{FIX}/ma2-lemond-journal.txt",
        out=out, sse=[str(bad_sse)],
    )
    assert rc == 1
    err = capsys.readouterr().err
    assert "cannot read SSE sidecar" in err
    assert "Traceback" not in err


def test_correlate_deeply_nested_sse_payload_clean_error(tmp_path, capsys):
    bad_sse = tmp_path / "deep.jsonl"
    bad_sse.write_text("data: " + "[" * 5000 + "]" * 5000 + "\n")
    out = tmp_path / "m.json"
    rc = run_correlate(
        f"{FIX}/ma2-pair1.json", f"{FIX}/ma2-lemond-journal.txt",
        out=out, sse=[str(bad_sse)],
    )
    assert rc == 1
    err = capsys.readouterr().err
    assert "cannot read SSE sidecar" in err
    assert "Traceback" not in err


def test_correlate_rejects_nan_in_sse_payload(tmp_path, capsys):
    bad_sse = tmp_path / "nan.jsonl"
    bad_sse.write_text('data: {"usage":{"completion_tokens":NaN}}\n')
    out = tmp_path / "m.json"
    rc = run_correlate(
        f"{FIX}/ma2-pair1.json", f"{FIX}/ma2-lemond-journal.txt",
        out=out, sse=[str(bad_sse)],
    )
    assert rc == 1
    err = capsys.readouterr().err
    assert "non-standard JSON constant" in err
    assert "Traceback" not in err


# --- strict JSON overflow / CLI boundary follow-ups -----------------------

def test_correlate_rejects_overflowing_json_number_in_clock(tmp_path, capsys):
    bad = tmp_path / "overflow-clock.json"
    bad.write_text(
        '{"traceEvents":[],"clock":{"realtime_ns":1e999,"monotonic_ns":1}}'
    )
    journal = tmp_path / "j.txt"
    journal.write_text("")
    argv = ["correlate", str(bad), "--journal", str(journal),
            "-o", str(tmp_path / "m.json")]
    rc = correlate.main(build_parser().parse_args(argv))
    assert rc == 1
    err = capsys.readouterr().err
    assert "non-finite JSON number" in err
    assert "Traceback" not in err


def test_correlate_rejects_overflowing_json_number_in_trace_event(
        tmp_path, capsys):
    bad = tmp_path / "overflow-event.json"
    bad.write_text(
        '{"traceEvents":[{"name":"x","ph":"i","ts":1e999,"pid":1,'
        '"tid":1,"args":{}}],"clock":{"realtime_ns":1,'
        '"monotonic_ns":1,"journal_tz_offset_s":-18000}}'
    )
    journal = tmp_path / "j.txt"
    journal.write_text("")
    argv = ["correlate", str(bad), "--journal", str(journal),
            "-o", str(tmp_path / "m.json")]
    rc = correlate.main(build_parser().parse_args(argv))
    assert rc == 1
    err = capsys.readouterr().err
    assert "non-finite JSON number" in err
    assert "Traceback" not in err


def test_correlate_ignores_overflowing_sidecar_with_warning(
        tmp_path, capsys):
    trace = tmp_path / "trace.json"
    trace.write_text(open(f"{FIX}/ma2-pair1.json").read())
    sidecar = tmp_path / "trace.power.jsonl"
    sidecar.write_text(
        '{"v":1,"clock":{"drift_ns":0}}\n'
        '{"v":1,"ts_trace_us":1e999,"power_mw":100}\n'
    )
    out = tmp_path / "m.json"
    rc = run_correlate(str(trace), f"{FIX}/ma2-lemond-journal.txt", out=out)
    assert rc == 0
    err = capsys.readouterr().err
    assert "ignoring power sidecar" in err
    assert "non-finite JSON number" in err
    assert "Traceback" not in err


def test_correlate_rejects_overflowing_sse_number_cleanly(tmp_path, capsys):
    bad_sse = tmp_path / "overflow.jsonl"
    bad_sse.write_text(
        'data: {"usage":{"completion_tokens":1e999}}\ndata: [DONE]\n'
    )
    out = tmp_path / "m.json"
    rc = run_correlate(
        f"{FIX}/ma2-pair1.json", f"{FIX}/ma2-lemond-journal.txt",
        out=out, sse=[str(bad_sse)],
    )
    assert rc == 1
    err = capsys.readouterr().err
    assert "non-finite JSON number" in err
    assert "Traceback" not in err


def test_correlate_build_merged_overflow_clean_error(
        tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        correlate, "build_merged",
        lambda *a, **k: (_ for _ in ()).throw(
            OverflowError("number overflow")
        ),
    )
    out = tmp_path / "m.json"
    rc = run_correlate(
        f"{FIX}/ma2-pair1.json", f"{FIX}/ma2-lemond-journal.txt", out=out
    )
    assert rc == 1
    err = capsys.readouterr().err
    assert "cannot build correlated trace" in err
    assert "Traceback" not in err


def test_cli_boundary_catches_valueerror_and_overflowerror(
        monkeypatch, capsys):
    from xdna_trace import cli, report as report_mod

    class Args:
        trace = "x.json"
        json = False
        correlated = None
        phases = False

    monkeypatch.setattr(report_mod, "main",
                        lambda args: (_ for _ in ()).throw(ValueError("bad")))
    assert cli.main(["report"]) == 1
    err = capsys.readouterr().err
    assert "invalid input" in err and "Traceback" not in err

    monkeypatch.setattr(report_mod, "main",
                        lambda args: (_ for _ in ()).throw(
                            OverflowError("huge")))
    assert cli.main(["report"]) == 1
    err = capsys.readouterr().err
    assert "invalid input" in err and "Traceback" not in err


def test_frame_propagates_into_merged_json(tmp_path):
    """FRAME-SPEC contract: the frame is data in the trace dict, so the
    deep copy in build_merged must carry it verbatim into the merged
    artifact — the merged trace is the artifact most likely to travel
    alone (attached to an issue), so its frame must not depend on the
    original trace staying next to it."""
    import shutil
    trace_in = tmp_path / "in.json"
    shutil.copy(f"{FIX}/ma2-pair1.json", trace_in)
    frame = {
        "frame_version": 1,
        "tool_version": "0.10.0",
        "kernel": "6.14.5",
        "trace_cmd": "3.4.0",
        "accel_device": "/dev/accel/accel0",
        "pci_id": "0x1022:0x17f0",
        "fw_version": "1.2.3",
        "tracepoints_enabled": ["xdna_job"],
        "power_sampling": {"interval_ms": 250, "present": True},
    }
    d = json.loads(trace_in.read_text())
    d["frame"] = frame
    trace_in.write_text(json.dumps(d))
    out = tmp_path / "merged.json"
    rc = run_correlate(str(trace_in), f"{FIX}/ma2-lemond-journal.txt", out=out)
    assert rc == 0
    merged = load(out)
    assert merged["frame"] == frame


def test_pre_frame_trace_merged_has_no_frame_key(tmp_path):
    """Absence stays absence: a pre-frame trace's merged output has no
    frame key at all — report's build_frame discloses it as null at
    render time; correlate never invents one."""
    out = tmp_path / "merged.json"
    rc = run_correlate(
        f"{FIX}/ma2-pair1.json",
        f"{FIX}/ma2-lemond-journal.txt",
        out=out,
    )
    assert rc == 0
    merged = load(out)
    assert "frame" not in merged
    assert "clock" in merged  # the join still needs the offset
