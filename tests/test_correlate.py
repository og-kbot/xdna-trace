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


def test_per_request_job_counts_match_containment(tmp_path):
    out = tmp_path / "merged.json"
    rc = run_correlate(
        f"{FIX}/ma2-pair1.json", f"{FIX}/ma2-lemond-journal.txt", out=out
    )
    assert rc == 0
    requests = load(out)["correlation"]["requests"]
    assert requests[0]["jobs"] == PAIR1_REQ1_JOBS
    assert requests[1]["jobs"] == 0  # pair1 trace lies outside req-2
    # cross-check: count bars by the same containment rule independently
    trace = load(f"{FIX}/ma2-pair1.json")
    r = requests[0]
    bars = [
        e
        for e in trace["traceEvents"]
        if e.get("ph") == "X" and e.get("name") == "NPU job"
    ]
    assert sum(1 for b in bars if r["start_ns"] <= b["ts"] * 1000 <= r["end_ns"]) == PAIR1_REQ1_JOBS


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


def _under_tz(tz, fn):
    import os
    import time

    old = os.environ.get("TZ")
    os.environ["TZ"] = tz
    time.tzset()
    try:
        fn()
    finally:
        if old is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old
        time.tzset()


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


def test_unbalanced_journal_error_names_the_cause(tmp_path, capsys):
    """fresh-eyes F2: the error must point at the cause, not just
    refuse — a broken session means the slice starts too early."""
    j = tmp_path / "j.txt"
    j.write_text(
        "Dec 05 18:36:40 host lemond[1]: 2026-12-05 18:36:40.000 [Info] "
        "(Server) POST /api/v1/chat/completions - Streaming\n"
        "Dec 05 18:36:42 host lemond[1]: 2026-12-05 18:36:42.000 [Info] "
        "(Server) POST /api/v1/chat/completions - Streaming\n")
    out = tmp_path / "m.json"
    argv = ["correlate", f"{FIX}/ma2-pair1.json", "--journal", str(j),
            "-o", str(out)]
    rc = correlate.main(build_parser().parse_args(argv))
    assert rc == 1
    assert "Narrow the --journal slice" in capsys.readouterr().err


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
