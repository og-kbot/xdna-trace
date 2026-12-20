"""E4: per-token job-phase decomposition (spec: docs/E4-SPEC.md).

Pure post-processing over the event list `report.summarize()` already
extracts — stdlib only, no I/O, no new capture. E4 groups complete
xdna_job pairs (run -> signaling fence, the exact pairing semantics
of report.job_pairs — imported, never forked) into repeating
per-token cycles and reports each cycle position's share of time,
plus the firmware mailbox bracket share.

Decision thresholds are PRE-REGISTERED in the spec (§Decision rule)
and must not be tuned to make fixtures or traces pass:

- H1 (weight-streaming): one position's median >= 2x the median of
  the others AND its share >= 50% of cycle time.
- H2 (firmware pacing): firmware bracket median >= position-median
  job duration, or bracket share >= 50% of cycle time.
- Uniform/inconclusive otherwise. An ambiguous firmware pairing
  count (kernel >= 7.3.9 dropped mbox id/opcode; temporal-nearest on
  channel cannot disambiguate a contested rx_worker) BLOCKS the H2
  assertion — counted, never guessed.

Cycle-purity gate (spec §Open questions, resolved by fixture — see
the spec's Open Questions section for the recorded decisions):
a decode window whose op mix purity is below PURITY_GATE with the
leading prefill burst included has that burst excluded before
ordinal grouping; the mode label discloses which path was taken.
"""
import re

from .report import _nearest_rank, job_pairs

# kernel >= 7.3.9 channel-only mbox shape, seen both as args["detail"]
# (captures parsed before the parse.py normalization) and — after the
# parse fix — as args["channel"]
_MAILBOX_CHANNEL_RE = re.compile(r"^xdna_mailbox\.\d+$")

# pre-registered thresholds (docs/E4-SPEC.md §Decision rule) —
# do not tune these to make a fixture pass
DOMINANCE_RATIO = 2.0
DOMINANCE_SHARE_PCT = 50.0
FIRMWARE_SHARE_PCT = 50.0

# cycle-purity gate (spec §Open questions Q1/Q2, fixture-resolved)
PURITY_GATE = 0.90


def _median(sorted_vals):
    """True median (even counts: mean of the middle pair)."""
    if not sorted_vals:
        return None
    n = len(sorted_vals)
    mid = n // 2
    return sorted_vals[mid] if n % 2 else (sorted_vals[mid - 1] + sorted_vals[mid]) / 2


def decode_window(pairs, span_us=None, prefill_estimate_us=None):
    """Decode-phase window: complete pairs inside the span, with the
    leading prefill burst excluded when it contaminates the cycle.

    v1 prefill separation per spec: exclude jobs whose start precedes
    span start + prefill estimate when the estimate is available;
    otherwise detect the burst operationally (leading jobs whose `op`
    differs from the window's modal op) and apply the purity gate.

    The op gate cannot see a prefill burst whose jobs share the decode
    op (observed on real 7.3.9 captures: op constant across the whole
    request). Two fallbacks, in order:

    1. Lane-purity gate: when the window's modal-hwctx fraction is below
       PURITY_GATE, the leading run of jobs on NON-modal lanes is a
       prefill burst (real-capture shape: prefill runs on its own hwctx
       lane, decode on the modal lane; decode-only jobs/token lands near
       the known value only after that burst is excluded). Failure
       modes, disclosed via the mode label: prefill interleaved on the
       decode lane is not detected; a decode window that genuinely uses
       two lanes concurrently would misclassify the minority lane's
       lead-in — the burst must be a minority of the window.
    2. Duration-cadence gate: a leading run of jobs whose run→fence
       duration is below half the window's median job duration.
       Failure mode: per-job duration scatter at the window head
       (observed on the real capture) defeats a leading-run test, so
       this gate only fires on cleanly bimodal single-lane windows.

    Returns (window_pairs, mode, prefill_excluded).
    mode is "ordinal-mod" (clean or burst-excluded window) or
    "span-inclusive-ordinal" (burst present but not excluded —
    disclosed, never hidden).
    """
    if span_us is not None:
        s0, s1 = span_us
        pairs = [d for d in pairs if s0 <= d["run"] and d["end"] <= s1]
    else:
        pairs = list(pairs)
    if not pairs:
        return pairs, "ordinal-mod", False

    ops = [d.get("op") for d in pairs]
    modal_op = max(set(ops), key=ops.count)
    ordered = sorted(pairs, key=lambda d: d["run"])
    burst = 0
    for d in ordered:
        if d.get("op") != modal_op:
            burst += 1
        else:
            break

    if prefill_estimate_us is not None and span_us is not None:
        cutoff = span_us[0] + prefill_estimate_us
        kept = [d for d in ordered if d["run"] >= cutoff]
        return kept, "ordinal-mod", True
    if burst == 0:
        # op gate saw nothing — try the lane-purity gate, then cadence
        lanes = [d.get("hwctx") for d in ordered]
        modal_lane = max(set(lanes), key=lanes.count)
        lane_purity = lanes.count(modal_lane) / len(ordered)
        lburst = 0
        for d in ordered:
            if d.get("hwctx") != modal_lane:
                lburst += 1
            else:
                break
        if (lburst and lane_purity < PURITY_GATE
                and lburst < len(ordered) // 2):
            return ordered[lburst:], "ordinal-mod", True
        c = _cadence_burst([
            (d["end"] - d["run"]) / 1000.0 for d in ordered])
        # a burst must be a minority of the window; a single slow lead-in
        # job is noise, not prefill
        if c and c < len(ordered) // 2:
            return ordered[c:], "ordinal-mod", True
        return ordered, "ordinal-mod", False
    purity = sum(1 for d in ordered if d.get("op") == modal_op) / len(ordered)
    if purity < PURITY_GATE:
        return ordered[burst:], "ordinal-mod", True
    return ordered, "span-inclusive-ordinal", False


def _cadence_burst(durs_ms):
    """Length of the leading run of jobs strictly below half the window's
    median job duration — the duration-cadence prefill signature. 0 when
    the window opens at or above that bar (no sub-median lead-in)."""
    med = _median(sorted(durs_ms))
    if not med:
        return 0
    thresh = med / 2.0
    n = 0
    for d in durs_ms:
        if d < thresh:
            n += 1
        else:
            break
    return n


def cycle_positions(pairs, k):
    """Group window pairs into per-cycle positions (ordinal mod k).

    Returns (positions, purity). Each position: jobs count,
    dur_ms_median / dur_ms_p95 (nearest-rank, the report convention),
    share_pct of total run->fence time in the window, hwctx/op mixes.
    purity is the minimum across positions of the modal-op fraction —
    the cycle-purity check (spec §Open questions Q2).
    """
    return _positions_from_groups([pairs], k)


def _positions_from_groups(groups, k):
    """Position grouping over per-request windows: the ordinal counter
    resets at each request boundary so cycle position stays aligned when
    a request's decode job count is not a multiple of k. "groups" is a
    list of chronologically ordered pair lists."""
    buckets = [[] for _ in range(k)]
    for g in groups:
        for i, d in enumerate(g):
            buckets[i % k].append(d)
    pairs = [d for g in groups for d in g]
    total_ms = sum((d["end"] - d["run"]) / 1000.0 for d in pairs)
    positions = []
    for pos in range(k):
        group = buckets[pos]
        if not group:
            positions.append({
                "pos": pos, "jobs": 0, "dur_ms_median": None,
                "dur_ms_p95": None, "share_pct": 0.0, "hwctx": {}, "op": {},
            })
            continue
        durs = sorted((d["end"] - d["run"]) / 1000.0 for d in group)
        hwctx, op = {}, {}
        for d in group:
            hwctx[d.get("hwctx")] = hwctx.get(d.get("hwctx"), 0) + 1
            op[d.get("op")] = op.get(d.get("op"), 0) + 1
        positions.append({
            "pos": pos,
            "jobs": len(group),
            "dur_ms_median": _median(durs),
            "dur_ms_p95": _nearest_rank(durs, 95),
            "share_pct": 100.0 * sum(durs) / total_ms if total_ms else 0.0,
            "hwctx": hwctx,
            "op": op,
        })
    purity = 1.0
    for p in positions:
        if p["jobs"]:
            modal = max(p["op"].values())
            purity = min(purity, modal / p["jobs"])
    return positions, purity


def firmware_brackets(events, span_us=None):
    """Firmware mailbox brackets: set_tail -> (IRQ) -> rx_worker on the
    same channel.

    Channel normalization: kernel >= 7.3.9 irq/rx events carry the
    channel in args["detail"] (bare 'xdna_mailbox.N' fmt, no id/opcode),
    while set_tail/set_head keep channel+id+opcode. Captures parsed
    before the parse.py normalization store that bare channel as
    args["detail"], so firmware_brackets accepts both shapes — this is
    what makes E4 runnable on existing capture JSON without a re-parse
    (the JSON already contains parsed args; report never re-runs
    parse_fields on it).

    Pairing rule (spec): the temporally NEAREST unmatched set_tail on
    the same channel before the rx_worker (equivalently: the nearest
    rx_worker after the set_tail). Kernel >= 7.3.9 dropped id/opcode
    from the mbox print fmts, so keyed pairing is impossible; when
    more than one unmatched set_tail could have produced the rx_worker
    (two pending on the same channel), the bracket is AMBIGUOUS:
    counted, never resolved by guess — but the nearest candidate is
    still paired, because nearest-in-time IS the pre-registered rule,
    and the contested older candidates are consumed with it so a
    stale tail cannot poison later cycles.

    Returns (brackets, ambiguous) where brackets is a list of
    (set_tail_ts, rx_ts, channel).
    """
    pending = {}
    brackets = []
    ambiguous = 0
    for e in sorted(events, key=lambda e: e["ts"]):
        name = e.get("name")
        if name not in ("mbox_set_tail", "mbox_rx_worker"):
            continue
        ts = e["ts"]
        if span_us is not None and not (span_us[0] <= ts <= span_us[1]):
            continue
        a = e.get("args", {})
        ch = a.get("channel")
        if ch is None:
            d = a.get("detail")
            if d and _MAILBOX_CHANNEL_RE.match(d.strip()):
                ch = d.strip()
        if name == "mbox_set_tail":
            pending.setdefault(ch, []).append(ts)
        else:
            cands = [t for t in pending.get(ch, []) if t <= ts]
            if not cands:
                continue
            if len(cands) > 1:
                ambiguous += 1
            nearest = max(cands)
            pending[ch] = [t for t in pending[ch] if t > ts]
            brackets.append((nearest, ts, ch))
    return brackets, ambiguous


PREFILL_RULE = (
    "prefill burst exclusion per request span, gates in order: "
    "(1) op-purity gate (leading non-modal-op run, purity < 0.90); "
    "(2) lane-purity gate (leading non-modal-hwctx run when modal-lane "
    "fraction < 0.90 — real-capture shape: prefill on its own hwctx "
    "lane); (3) duration-cadence gate (leading jobs below half the "
    "window median). Failure modes, disclosed as mode label "
    "span-inclusive-ordinal when nothing is excluded: prefill sharing "
    "the decode lane and op is not detected; per-job duration scatter "
    "defeats gate 3"
)


def decompose(pairs, events, completion_tokens=None, span_us=None,
              prefill_estimate_us=None, request_spans_us=None):
    """Full phase_decomposition section, or (None, note) when the
    input is degenerate — the section is omitted with a note, never
    invented (the v0.6+ energy precedent).

    request_spans_us: per-request correlate spans [(start_us, end_us)]
    (E3 output). When present, the decode window is computed PER REQUEST
    — the prefill exclusion runs inside each request, and the cycle
    ordinal resets at each request boundary — instead of one global
    min/max span that mixes every request's prefill burst into the
    window.
    """
    if request_spans_us:
        windows = []
        prefill_excluded = False
        for sp in request_spans_us:
            in_span = [d for d in pairs
                       if sp[0] <= d["run"] and d["end"] <= sp[1]]
            w, _m, exc = decode_window(in_span)
            windows.append(w)
            prefill_excluded = prefill_excluded or exc
        window = [d for w in windows for d in w]
        # per-request spans imply prefill exists inside each span (each
        # request carries a prompt), so an unexcluded window must be
        # labeled span-inclusive — the gate failing to detect the burst
        # (e.g. prefill longer than decode) is disclosed, never silent
        mode = "ordinal-mod" if prefill_excluded else "span-inclusive-ordinal"
        groups = windows
    else:
        window, mode, prefill_excluded = decode_window(
            pairs, span_us, prefill_estimate_us)
        groups = [window]
    if len(window) < 2:
        return None, "phase decomposition omitted: no complete job pairs " \
            "in the decode window"
    if not completion_tokens:
        return None, "phase decomposition omitted: --correlated required " \
            "(jobs_per_token is the E3 prerequisite)"
    jobs_per_token = len(window) / completion_tokens
    k = round(jobs_per_token)
    if k < 1:
        return None, "phase decomposition omitted: cycle length k < 1 " \
            f"(jobs_per_token {jobs_per_token:.3f})"
    tokens = completion_tokens
    if tokens < 2:
        return None, "phase decomposition omitted: fewer than 2 " \
            "completion tokens in the correlated span"

    # incomplete pairs: fence starts in a span with no signaling fence
    # at all — counted, never invented. Complete pairs EXCLUDED from the
    # decode window (prefill burst) are deliberately omitted, not
    # incomplete, so completeness is judged against all fence pairs.
    complete = {(d["args"]["fence_ctx"], d["args"]["fence_seqno"])
                for d in pairs}
    incomplete = 0
    for e in events:
        if e.get("name") != "xdna_job":
            continue
        a = e.get("args", {})
        if a.get("phase") != "job run":
            continue
        if request_spans_us:
            if not any(s[0] <= e["ts"] <= s[1] for s in request_spans_us):
                continue
        elif span_us is not None and not (span_us[0] <= e["ts"] <= span_us[1]):
            continue
        if (a.get("fence_ctx"), a.get("fence_seqno")) not in complete:
            incomplete += 1

    positions, purity = _positions_from_groups(groups, k)
    meds = [p["dur_ms_median"] for p in positions if p["dur_ms_median"]]

    bracket_span = span_us
    if request_spans_us:
        bracket_span = (min(s[0] for s in request_spans_us),
                        max(s[1] for s in request_spans_us))
    brackets, ambiguous = firmware_brackets(events, bracket_span)
    bracket_ms = sorted((rx - st) / 1000.0 for st, rx, _ch in brackets)
    bracket_median = _median(bracket_ms)
    cycle_ms = None
    if tokens:
        # stage-5 correction: cycle time is the SUM of per-request decode
        # spans, not the whole multi-request wall-clock window. The old
        # (max end - min run) form divided by tokens across inter-request
        # idle gaps, diluting bracket_share_pct. The single-window path
        # (groups == [window]) is arithmetically unchanged.
        span_ms = sum(
            (max(d["end"] for d in g) - min(d["run"] for d in g)) / 1000.0
            for g in groups if g)
        cycle_ms = span_ms / tokens
    bracket_share = (
        100.0 * bracket_median / cycle_ms
        if bracket_median is not None and cycle_ms else None)

    # pre-registered decision rule (§Decision rule), in spec order:
    # H1 first, then H2; ambiguity blocks the H2 assertion only.
    dominance = None
    h1_pos = None
    for p in positions:
        if not p["dur_ms_median"] or p["jobs"] < 1:
            continue
        others = list(meds)
        others.remove(p["dur_ms_median"])
        others_median = _median(sorted(others)) if others else None
        if (others_median and p["dur_ms_median"] >= DOMINANCE_RATIO * others_median
                and p["share_pct"] >= DOMINANCE_SHARE_PCT):
            h1_pos = p["pos"]
            break
    fw = (
        bracket_median is not None
        and meds
        and (bracket_median >= _median(meds)
             or (bracket_share is not None
                 and bracket_share >= FIRMWARE_SHARE_PCT))
    )
    if h1_pos is not None:
        dominance = f"position-{h1_pos}"
    elif fw and ambiguous:
        # contested rx_worker: H2 must not be asserted from a guess
        dominance = "inconclusive"
    elif fw:
        dominance = "firmware"
    else:
        dominance = "uniform"

    section = {
        "mode": mode,
        "k": k,
        "jobs_per_token": round(jobs_per_token, 4),
        "tokens": tokens,
        "decode_jobs": len(window),
        "residual_jobs": len(window) - k * tokens
        if len(window) > k * tokens else 0,
        "cycle_purity": round(purity, 4),
        "positions": [
            {
                "pos": p["pos"],
                "jobs": p["jobs"],
                "dur_ms_median": None if p["dur_ms_median"] is None
                else round(p["dur_ms_median"], 4),
                "dur_ms_p95": None if p["dur_ms_p95"] is None
                else round(p["dur_ms_p95"], 4),
                "share_pct": round(p["share_pct"], 2),
                "hwctx": p["hwctx"],
                "op": p["op"],
            }
            for p in positions
        ],
        "firmware": {
            "bracket_ms_median": None if bracket_median is None
            else round(bracket_median, 4),
            "bracket_share_pct": None if bracket_share is None
            else round(bracket_share, 2),
            "pairing": "temporal-nearest (channel)",
            "ambiguous": ambiguous,
        },
        "incomplete_pairs": incomplete,
        "dominance": dominance,
    }
    section["prefill_rule"] = PREFILL_RULE
    if prefill_excluded:
        section["prefill_excluded"] = True
    return section, None
