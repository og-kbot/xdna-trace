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
from .report import _nearest_rank, job_pairs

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
        return ordered, "ordinal-mod", False
    purity = sum(1 for d in ordered if d.get("op") == modal_op) / len(ordered)
    if purity < PURITY_GATE:
        return ordered[burst:], "ordinal-mod", True
    return ordered, "span-inclusive-ordinal", False


def cycle_positions(pairs, k):
    """Group window pairs into per-cycle positions (ordinal mod k).

    Returns (positions, purity). Each position: jobs count,
    dur_ms_median / dur_ms_p95 (nearest-rank, the report convention),
    share_pct of total run->fence time in the window, hwctx/op mixes.
    purity is the minimum across positions of the modal-op fraction —
    the cycle-purity check (spec §Open questions Q2).
    """
    total_ms = sum((d["end"] - d["run"]) / 1000.0 for d in pairs)
    positions = []
    for pos in range(k):
        group = [d for i, d in enumerate(pairs) if i % k == pos]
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
        ch = e.get("args", {}).get("channel")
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


def decompose(pairs, events, completion_tokens=None, span_us=None,
              prefill_estimate_us=None):
    """Full phase_decomposition section, or (None, note) when the
    input is degenerate — the section is omitted with a note, never
    invented (the v0.6+ energy precedent)."""
    window, mode, prefill_excluded = decode_window(
        pairs, span_us, prefill_estimate_us)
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

    # incomplete pairs: fence starts in the window with no signaling
    # fence — counted, never invented
    complete = {(d["args"]["fence_ctx"], d["args"]["fence_seqno"])
                for d in window}
    incomplete = 0
    for e in events:
        if e.get("name") != "xdna_job":
            continue
        a = e.get("args", {})
        if a.get("phase") != "job run":
            continue
        if span_us is not None and not (span_us[0] <= e["ts"] <= span_us[1]):
            continue
        if (a.get("fence_ctx"), a.get("fence_seqno")) not in complete:
            incomplete += 1

    positions, purity = cycle_positions(window, k)
    meds = [p["dur_ms_median"] for p in positions if p["dur_ms_median"]]

    brackets, ambiguous = firmware_brackets(events, span_us)
    bracket_ms = sorted((rx - st) / 1000.0 for st, rx, _ch in brackets)
    bracket_median = _median(bracket_ms)
    cycle_ms = None
    if tokens:
        cycle_ms = (max(d["end"] for d in window)
                    - min(d["run"] for d in window)) / 1000.0 / tokens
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
    if prefill_excluded:
        section["prefill_excluded"] = True
    return section, None
