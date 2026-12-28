"""E4 fixture tests (docs/DESIGN.md §E4 §Tests) — synthetic Chrome-Trace
events, no hardware. Every pre-registered decision threshold comes
from the spec and is asserted, not tuned.

Fixture builders emit the same event shapes parse.py produces from
`trace-cmd report` text: xdna_job instants keyed by fence
(ctx, seqno) with phases "job run"/"signaling fence" plus op, and
mbox_set_tail / mbox_rx_worker instants carrying a channel.
"""
import json

import pytest

from conftest import load_report_text  # noqa: F401  (suite convention)
from xdna_trace import cli
from xdna_trace.phases import decompose, decode_window, firmware_brackets
from xdna_trace.report import job_pairs, summarize

HWCTX = "hwctx.200001.14"
CHANNEL = "xdna_mailbox.137"


def _ev(name, ts_us, **args):
    return {
        "name": name,
        "cat": "amdxdna",
        "ph": "i",
        "ts": ts_us,
        "pid": 0,
        "tid": 0,
        "args": {"comm": "flm", "cpu": 0, **args},
    }


def decode_jobs(t0, tokens, durs_ms, op=0, gap_us=100, seq0=0):
    """tokens cycles of len(durs_ms) jobs; position p lasts durs_ms[p].
    seq0 offsets the fence stream so separate calls never collide.
    Returns (events, end_ts)."""
    events = []
    t = t0
    seq = seq0
    for _tok in range(tokens):
        for dms in durs_ms:
            d = dms * 1000
            events.append(_ev("xdna_job", t, fence_ctx=1, fence_seqno=seq,
                              hwctx=HWCTX, hseq=seq, phase="job run", op=op))
            events.append(_ev("xdna_job", t + d, fence_ctx=1,
                              fence_seqno=seq, hwctx=HWCTX, hseq=seq,
                              phase="signaling fence", op=op))
            seq += 1
            t += d
        t += gap_us
    return events, t


def prefill_burst(t0, jobs, dur_ms=1.0):
    """A prefill burst: jobs with a distinct op (208-job quanta per
    spec) and a distinct fence ctx, before the decode cadence."""
    events = []
    t = t0
    for seq in range(jobs):
        d = dur_ms * 1000
        events.append(_ev("xdna_job", t, fence_ctx=2, fence_seqno=seq,
                          hwctx=HWCTX, hseq=seq, phase="job run", op=99))
        events.append(_ev("xdna_job", t + d, fence_ctx=2, fence_seqno=seq,
                          hwctx=HWCTX, hseq=seq, phase="signaling fence",
                          op=99))
        t += d
    return events, t


def bracket(events, t, dur_us=2000):
    """One firmware mailbox bracket: set_tail now, rx_worker dur later
    (7.3.9-style: channel only, no id/opcode)."""
    return events + [
        _ev("mbox_set_tail", t, channel=CHANNEL),
        _ev("mbox_rx_worker", t + dur_us, channel=CHANNEL),
    ]


def span_of(events):
    ts = [e["ts"] for e in events]
    return (min(ts), max(ts))


def run_phases(events, completion_tokens):
    return decompose(job_pairs(events), events,
                     completion_tokens=completion_tokens,
                     span_us=span_of(events))


# --- known 3-job cycle: position 1 dominance recovered ---------------

def test_known_three_job_cycle_position1_dominates():
    events, _end = decode_jobs(1_000_000, tokens=20, durs_ms=[1, 10, 1])
    section, note = run_phases(events, completion_tokens=20)
    assert note is None
    assert section["k"] == 3
    assert section["jobs_per_token"] == 3.0
    assert section["decode_jobs"] == 60
    assert section["dominance"] == "position-1"
    pos1 = section["positions"][1]
    # pre-registered H1 thresholds: median >= 2x others AND share >= 50%
    assert pos1["dur_ms_median"] == pytest.approx(10.0)
    assert pos1["share_pct"] == pytest.approx(100.0 * 10 / 12, abs=0.5)
    assert section["cycle_purity"] == pytest.approx(1.0)


def test_position_shares_sum_to_100():
    events, _end = decode_jobs(0, tokens=15, durs_ms=[2, 3, 1])
    section, _ = run_phases(events, completion_tokens=15)
    assert sum(p["share_pct"] for p in section["positions"]) == \
        pytest.approx(100.0, abs=0.5)


# --- uniform cycle + long mailbox brackets: firmware dominance -------

def test_uniform_cycle_long_brackets_firmware_dominance():
    events = []
    t = 1_000_000
    for _tok in range(20):
        events = bracket(events, t - 1000, dur_us=2000)
        ev, t = decode_jobs(t, tokens=1, durs_ms=[1, 1, 1], gap_us=0,
                            seq0=3 * _tok)
        events += ev
    section, note = run_phases(events, completion_tokens=20)
    assert note is None
    fw = section["firmware"]
    assert fw["ambiguous"] == 0
    assert fw["pairing"] == "temporal-nearest (channel)"
    assert fw["bracket_ms_median"] == pytest.approx(2.0)
    assert fw["bracket_share_pct"] > 50.0
    # pre-registered H2: bracket median >= position median job duration
    assert fw["bracket_ms_median"] > section["positions"][0]["dur_ms_median"]
    assert section["dominance"] == "firmware"


# --- fractional jobs/token: residual reported, never equalized -------

def test_fractional_jobs_per_token_residual_reported():
    events, _end = decode_jobs(0, tokens=202, durs_ms=[1, 1, 1])
    # one extra job: 607 jobs / 200 tokens -> 3.035, k=3, residual 7
    events += [
        _ev("xdna_job", 9_999_999, fence_ctx=1, fence_seqno=9999,
            hwctx=HWCTX, hseq=9999, phase="job run", op=0),
        _ev("xdna_job", 10_000_999, fence_ctx=1, fence_seqno=9999,
            hwctx=HWCTX, hseq=9999, phase="signaling fence", op=0),
    ]
    section, note = run_phases(events, completion_tokens=200)
    assert note is None
    assert section["jobs_per_token"] == pytest.approx(3.035, abs=1e-3)
    assert section["k"] == 3
    assert section["residual_jobs"] == 7
    counts = [p["jobs"] for p in section["positions"]]
    assert sum(counts) == 607
    assert len(set(counts)) > 1  # drift shows up as unequal counts


# --- ambiguous channel-only mbox pairing: counted, H2 not asserted --

def test_ambiguous_brackets_counted_h2_not_asserted():
    events = []
    t = 1_000_000
    for tok in range(20):
        if tok == 10:  # contested rx_worker: two pending set_tails
            events.append(_ev("mbox_set_tail", t - 1000, channel=CHANNEL))
            events.append(_ev("mbox_set_tail", t - 900, channel=CHANNEL))
            events.append(_ev("mbox_rx_worker", t + 7000, channel=CHANNEL))
        else:
            events = bracket(events, t - 1000, dur_us=2000)
        ev, t = decode_jobs(t, tokens=1, durs_ms=[1, 1, 1], gap_us=0,
                            seq0=3 * tok)
        events += ev
    brackets, ambiguous = firmware_brackets(events, span_of(events))
    assert ambiguous == 1
    section, note = run_phases(events, completion_tokens=20)
    assert note is None
    assert section["firmware"]["ambiguous"] == 1
    # firmware condition holds, but the pairing is contested:
    # dominance must NOT assert "firmware"
    assert section["dominance"] != "firmware"
    assert section["dominance"] == "inconclusive"


# --- prefill burst: purity gate excludes it (spec open question 1) --

def test_prefill_burst_excluded_by_purity_gate():
    events, t = prefill_burst(0, jobs=208, dur_ms=1.0)
    ev, _end = decode_jobs(t, tokens=100, durs_ms=[1, 1, 1])
    events += ev
    section, note = run_phases(events, completion_tokens=100)
    assert note is None
    # with the burst included purity would be 300/508 = 59% < 90% gate
    assert section["mode"] == "ordinal-mod"
    assert section["prefill_excluded"] is True
    assert section["decode_jobs"] == 300
    assert section["jobs_per_token"] == pytest.approx(3.0)
    # position purity: no prefill op (99) leaked into any position
    for p in section["positions"]:
        assert set(p["op"]) == {0}
        assert p["jobs"] == 100


# --- degenerate inputs: section omitted with note, exit codes stable

def _note_only(events, completion_tokens):
    section, note = decompose(job_pairs(events), events,
                              completion_tokens=completion_tokens,
                              span_us=span_of(events))
    assert section is None
    assert note and "omitted" in note
    return note


def test_no_complete_pairs_omitted():
    events = [
        _ev("xdna_job", 1000, fence_ctx=1, fence_seqno=0, hwctx=HWCTX,
            hseq=0, phase="job run", op=0),
        _ev("xdna_job", 2000, fence_ctx=1, fence_seqno=1, hwctx=HWCTX,
            hseq=1, phase="job run", op=0),
    ]
    _note_only(events, 10)


def test_fewer_than_two_tokens_omitted():
    events, _end = decode_jobs(0, tokens=3, durs_ms=[1, 1, 1])
    _note_only(events, 1)


def test_missing_correlate_omitted():
    events, _end = decode_jobs(0, tokens=3, durs_ms=[1, 1, 1])
    _note_only(events, None)


def test_report_cli_exit_codes_and_notes(tmp_path, capsys):
    trace = {"traceEvents": decode_jobs(0, tokens=5, durs_ms=[1, 1, 1])[0]}
    tpath = tmp_path / "t.json"
    tpath.write_text(json.dumps(trace))
    merged = {
        "correlation": {"requests": [{
            "request_id": "req-1", "start_ns": 0,
            "end_ns": int(span_of(trace["traceEvents"])[1] * 1000),
            "completion_tokens": 5, "duration_s": 0.015,
            "jobs": 15, "lane_max_pct": 97.4, "p50_ms": 1.0,
        }]}
    }
    mpath = tmp_path / "t.correlated.json"
    mpath.write_text(json.dumps(merged))

    # --phases without --correlated: note, exit 0
    args = cli.build_parser().parse_args(
        ["report", str(tpath), "--phases", "--json"])
    assert cli_report(args) == 0
    assert "phase_decomposition_note" in json.loads(capsys.readouterr().out)
    capsys.readouterr()

    # --phases --correlated --json: full section, exit 0
    args = cli.build_parser().parse_args(
        ["report", str(tpath), "--phases", "--correlated", str(mpath), "--json"])
    assert cli_report(args) == 0
    # stdout carries the summary JSON followed by the request section
    out = json.JSONDecoder().raw_decode(capsys.readouterr().out)[0]
    assert out["phase_decomposition"]["dominance"] == "uniform"
    capsys.readouterr()

    # default (no --phases): no phase keys at all
    args = cli.build_parser().parse_args(["report", str(tpath), "--json"])
    assert cli_report(args) == 0
    out = json.loads(capsys.readouterr().out)
    assert "phase_decomposition" not in out
    assert "phase_decomposition_note" not in out


def cli_report(args):
    from xdna_trace import report as report_mod
    return report_mod.main(args)


# --- summarize-level contract ----------------------------------------

def test_summarize_default_output_has_no_phase_keys():
    events, _end = decode_jobs(0, tokens=5, durs_ms=[1, 1, 1])
    s = summarize({"traceEvents": events})
    assert "phase_decomposition" not in s
    assert "phase_decomposition_note" not in s


def test_summarize_phases_via_correlate_inputs():
    events, end = decode_jobs(0, tokens=10, durs_ms=[1, 5, 1])
    s = summarize({"traceEvents": events}, phases=True,
                  completion_tokens=10, decode_span_us=(0, end))
    sec = s["phase_decomposition"]
    assert sec["dominance"] == "position-1"
    assert sec["mode"] == "ordinal-mod"


# --- kernel 7.3.9 real event shapes: detail-borne channel -------------
# On 7.3.9 the mbox_irq_handle / mbox_rx_worker print fmts carry only
# the bare channel ("xdna_mailbox.118") — captures parsed before the
# parse.py normalization store it as args["detail"]. firmware_brackets
# must pair those with set_tail's args["channel"]. Shapes below mirror
# the real capture (no captured content): irq has comm 'fw-irq' + cpu,
# rx_worker runs on a kworker lane; set_tail keeps id/opcode.

def _irq(ts_us, ch):
    return _ev("mbox_irq_handle", ts_us, comm="fw-irq", cpu=5, detail=ch)


def _rx(ts_us, ch):
    return _ev("mbox_rx_worker", ts_us, comm="kworker/u64:16", cpu=1,
               detail=ch)


def _tail(ts_us, ch):
    return _ev("mbox_set_tail", ts_us, channel=ch, id="0x1d000081",
               opcode="0x18")


def test_739_channel_only_irq_rx_pairing_recovered():
    events = [
        _tail(1_000_000, CHANNEL),
        _irq(1_000_500, CHANNEL),
        _rx(1_001_000, CHANNEL),
    ]
    brackets, ambiguous = firmware_brackets(events, span_of(events))
    assert ambiguous == 0
    assert brackets == [(1_000_000, 1_001_000, CHANNEL)]


def test_739_shape_pairs_into_decompose_and_can_assert_h2():
    # full decompose with detail-borne irq/rx: firmware bracket visible,
    # long enough to assert firmware per the pre-registered rule
    events = []
    t = 1_000_000
    for tok in range(20):
        events += [_tail(t - 1000, CHANNEL), _irq(t - 500, CHANNEL),
                   _rx(t + 1000, CHANNEL)]
        ev, t = decode_jobs(t + 1100, tokens=1, durs_ms=[1, 1, 1],
                            gap_us=0, seq0=3 * tok)
        events += ev
    section, note = run_phases(events, completion_tokens=20)
    assert note is None
    fw = section["firmware"]
    assert fw["ambiguous"] == 0
    assert fw["bracket_ms_median"] == pytest.approx(2.0)
    assert section["dominance"] == "firmware"


def test_739_ambiguous_detail_shape_verdict_withheld():
    # same contested-rx fixture as above but with the 7.3.9 detail shape
    events = []
    t = 1_000_000
    for tok in range(20):
        if tok == 10:
            events += [_tail(t - 1000, CHANNEL), _tail(t - 900, CHANNEL),
                       _irq(t - 400, CHANNEL), _rx(t + 7000, CHANNEL)]
        else:
            events += [_tail(t - 1000, CHANNEL), _irq(t - 500, CHANNEL),
                       _rx(t + 1000, CHANNEL)]
        ev, t = decode_jobs(t + 1100, tokens=1, durs_ms=[1, 1, 1],
                            gap_us=0, seq0=3 * tok)
        events += ev
    _brackets, ambiguous = firmware_brackets(events, span_of(events))
    assert ambiguous == 1
    section, note = run_phases(events, completion_tokens=20)
    assert note is None
    assert section["firmware"]["ambiguous"] == 1
    assert section["dominance"] == "inconclusive"


# --- duration-cadence prefill gate (real-capture shape) ---------------
# On the real 7.3.9 capture prefill and decode jobs share ONE op, so the
# op gate sees nothing; the prefill burst is a leading run of SHORT jobs
# followed by steady decode jobs. Fixtures use that duration signature.

def test_cadence_gate_excludes_leading_short_prefill_same_op():
    # 30 prefill jobs at 1 ms, then 10 tokens of 5 ms decode jobs —
    # all op 0 (indistinguishable by op, as observed on the capture)
    burst, _ = prefill_burst(0, jobs=25, dur_ms=1.0)
    events = list(burst)
    # prefill_burst uses op 99; force the same-op capture shape
    for e in events:
        e["args"]["op"] = 0
    ev, _end = decode_jobs(events[-1]["ts"] + 1000, tokens=10,
                           durs_ms=[5, 5, 5])
    events += ev
    window, mode, excluded = decode_window(job_pairs(events))
    assert excluded is True
    assert mode == "ordinal-mod"
    assert len(window) == 30
    assert all((d["end"] - d["run"]) == 5000 for d in window)


def test_cadence_gate_failure_mode_long_prefill_not_excluded():
    # failure mode, documented in PREFILL_RULE: prefill jobs LONGER than
    # decode jobs are not detected by the cadence gate; on per-request
    # correlate spans (where prefill is known to exist inside each span)
    # that must surface as the span-inclusive label, never silently
    burst, _ = prefill_burst(0, jobs=25, dur_ms=10.0)
    events = list(burst)
    for e in events:
        e["args"]["op"] = 0
    ev, end = decode_jobs(events[-1]["ts"] + 1000, tokens=10,
                          durs_ms=[5, 5, 5])
    events += ev
    section, note = decompose(job_pairs(events), events,
                              completion_tokens=10,
                              request_spans_us=[(0, end)])
    assert note is None
    assert section.get("prefill_excluded") is None
    assert section["mode"] == "span-inclusive-ordinal"
    assert section["decode_jobs"] == 55


def test_per_request_spans_prefill_excluded_and_ordinal_reset():
    # two sequential requests, each with its own prefill burst + decode
    # stream; per-request spans must exclude each burst and reset the
    # cycle ordinal at each request boundary
    all_events = []
    spans = []
    t = 0
    for req in range(2):
        t += 1_000_000
        burst, t2 = prefill_burst(t, jobs=20, dur_ms=1.0)
        burst = list(burst)
        for e in burst:
            e["args"]["op"] = 0
        all_events += burst
        ev, t2 = decode_jobs(t2 + 1000, tokens=10, durs_ms=[5, 5, 5],
                             seq0=100 * req)
        all_events += ev
        spans.append((t, t2))
    section, note = decompose(job_pairs(all_events), all_events,
                              completion_tokens=20,
                              request_spans_us=spans)
    assert note is None
    assert section["prefill_excluded"] is True
    assert section["decode_jobs"] == 60  # 2 x 30 decode jobs
    assert section["jobs_per_token"] == pytest.approx(3.0)
    # ordinal reset: both requests contribute equal counts per position
    counts = [p["jobs"] for p in section["positions"]]
    assert counts == [20, 20, 20]
    assert "lane-purity gate" in section["prefill_rule"]
    assert "Failure modes" in section["prefill_rule"]


def test_prefill_rule_always_disclosed():
    events, _end = decode_jobs(0, tokens=5, durs_ms=[1, 1, 1])
    section, note = run_phases(events, completion_tokens=5)
    assert note is None
    assert "Failure modes" in section["prefill_rule"]


# --- human output (fmt_phases) ----------------------------------------

def test_fmt_phases_human_output_smoke():
    from xdna_trace.report import fmt_phases
    events, _end = decode_jobs(0, tokens=5, durs_ms=[1, 1, 1])
    section, _ = run_phases(events, completion_tokens=5)
    lines = fmt_phases(section)
    assert any(line.startswith("  pos 0:") for line in lines)
    assert any("dominance:" in line for line in lines)
    assert any("firmware bracket:" in line for line in lines)


def test_lane_purity_gate_excludes_leading_minority_lane_burst():
    # real 7.3.9 capture shape: prefill runs on its OWN hwctx lane, op
    # is constant, and per-job durations scatter (defeating a pure
    # duration leading-run test); decode runs on the modal lane
    events = []
    t = 0
    for seq in range(20):  # prefill lane: 20 jobs, scattered durations
        d = (1 + (seq % 5)) * 1000
        events.append(_ev("xdna_job", t, fence_ctx=3, fence_seqno=seq,
                          hwctx="hwctx.200001.13", hseq=seq,
                          phase="job run", op=0))
        events.append(_ev("xdna_job", t + d, fence_ctx=3, fence_seqno=seq,
                          hwctx="hwctx.200001.13", hseq=seq,
                          phase="signaling fence", op=0))
        t += d
    ev, _end = decode_jobs(t + 1000, tokens=10, durs_ms=[9, 40, 55],
                           seq0=100)
    events += ev
    window, mode, excluded = decode_window(job_pairs(events))
    assert excluded is True
    assert mode == "ordinal-mod"
    assert len(window) == 30
    assert all(d["hwctx"] == HWCTX for d in window)
    # decompose over the request span: decode-only jobs/token recovered
    section, note = decompose(job_pairs(events), events,
                              completion_tokens=10,
                              request_spans_us=[(0, _end)])
    assert note is None
    assert section["prefill_excluded"] is True
    assert section["decode_jobs"] == 30
    assert section["jobs_per_token"] == pytest.approx(3.0)
    assert section["k"] == 3


# --- stage-5 regression: inter-request idle gap must NOT dilute ------
#     bracket_share_pct. cycle_ms is the SUM of per-request decode
#     spans, never the whole multi-request wall-clock window.

def test_idle_gap_between_requests_does_not_collapse_bracket_share():
    ev1, end1 = decode_jobs(1_000_000, tokens=10, durs_ms=[1, 10, 1],
                            seq0=0)
    ev2, end2 = decode_jobs(6_000_000, tokens=10, durs_ms=[1, 10, 1],
                            seq0=30)
    # one 2 ms firmware bracket per request, inside each request span
    events = bracket(bracket(ev1 + ev2, 1_000_000), 6_000_000)
    # 5-second idle gap between the two request spans
    section, note = decompose(job_pairs(events), events,
                              completion_tokens=20,
                              request_spans_us=[(1_000_000, end1),
                                                (6_000_000, end2)])
    assert note is None
    assert section["dominance"] == "position-1"
    fw = section["firmware"]
    assert fw["bracket_ms_median"] == pytest.approx(2.0)
    # cycle_ms = sum of spans / tokens ~= 12.1 ms (12 ms of decode per
    # token); a 2 ms bracket is ~16% of the cycle. Under the old
    # whole-window form the 5 s idle gap would push cycle_ms to
    # ~256 ms and the share would collapse to <1%.
    assert fw["bracket_share_pct"] == pytest.approx(16.5, abs=2.0)
    assert fw["bracket_share_pct"] > 10.0
