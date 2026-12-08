"""Parse `trace-cmd report` text output of amdxdna tracepoints into
Chrome Trace Event format (Perfetto / chrome://tracing).

Port of the v0.1 prototype `xdna_trace_export.py` (baseline, stdlib
only), extended (v0.2 Task 3a) to parse `amdxdna_debug_point` as point
events with phase labels ("job received", "job pushed", ...) on the
submitting process's lane. The v0.1 prefix-filter gap that dropped
these events is closed deliberately here.

Event-name policy:
- handled names are counted and parsed;
- known-but-unhandled names are counted in stats["unhandled_known"];
- unknown names produce a stderr warning per name (never silent) and
  are counted in stats["unknown"].

Lanes (pid/tid mapping):
  - submitting process (flm, lemond, ...) -> its real pid
  - firmware IRQ  -> pid 0, tid = -(cpu + 1)
  - kworker       -> its real tid
"""
import json
import re
import sys

# Events known to the parser (mirrors tracepoints.KNOWN_EVENTS).
KNOWN_EVENTS = frozenset(
    (
        "amdxdna_debug_point",
        "mbox_irq_handle",
        "mbox_rx_worker",
        "mbox_set_head",
        "mbox_set_tail",
        "xdna_job",
    )
)

# comm is non-greedy up to the trailing "-PID [CPU]" anchor so kernel
# comms with brackets, slashes, colons or spaces (e.g. "<idle>-0",
# "kworker/u64:4-200102") all match; the v0.1 pattern dropped
# "<idle>-0" lines and silently undercounted mbox_irq_handle.
EVENT_RE = re.compile(
    r"^\s*(?P<comm>.+?)-(?P<pid>\d+)\s+\[(?P<cpu>\d+)\]\s+"
    r"(?P<flags>[\w\.dDhH\.]*)\s+(?P<ts>[\d\.]+):\s+"
    r"(?P<event>[\w]+):\s*(?P<rest>.*)$"
)

JOB_RE = re.compile(
    r"fence=\(context:(?P<ctx>\d+),\s*seqno:(?P<seq>\d+)\),\s*"
    r"(?P<hwctx>[\w\.]+)\s*seq#:(?P<hseq>\d+)\s+(?P<phase>[\w ]+?),\s*op=(?P<op>\d+)"
)

# capture-clock calibration markers written by `record` via trace_marker:
# the ftrace clock ([local] sched_clock) can drift from CLOCK_MONOTONIC
# (observed ~2.1 s over a 46 h boot), so each capture embeds markers
# whose wall/mono we know exactly, letting parse compute the true
# ftrace<->wall offset instead of assuming the clocks agree.
MARKER_TAG = "XDNA-TRACE-MARK"
MARKER_RE = re.compile(
    MARKER_TAG + r"\s+wall=(?P<wall>\d+)\s+mono=(?P<mono>\d+)"
)

# amdxdna_debug_point rest: 'flm-real:0 job received' or
# 'hwctx.200001.13:52 job pushed'
DEBUG_POINT_RE = re.compile(r"^(?P<ctx>[\w\.\-:]+)\s+(?P<phase>[\w ]+)$")


def parse_debug_point(rest):
    m = DEBUG_POINT_RE.match(rest.strip())
    if not m:
        return None
    return {"ctx": m.group("ctx"), "phase": m.group("phase").strip()}


def parse_fields(rest):
    """mbox events look like: 'xdna_mailbox.137 id 0x1d000029 opcode 0x2'"""
    m = JOB_RE.match(rest)
    if m:
        return {
            "fence_ctx": int(m.group("ctx")),
            "fence_seqno": int(m.group("seq")),
            "hwctx": m.group("hwctx"),
            "hseq": int(m.group("hseq")),
            "phase": m.group("phase").strip(),
            "op": int(m.group("op")),
        }
    args = {}
    m = re.match(r"^(xdna_mailbox\.\d+)\s+(.*)$", rest)
    if m:
        args["channel"] = m.group(1)
        for key, val in re.findall(r"\b(id|opcode)\s+(\S+)", m.group(2)):
            args[key] = val
    else:
        args["detail"] = rest.strip()
    return args


def parse_report(lines):
    """Parse `trace-cmd report` text lines into a Chrome Trace dict.

    Returns (trace_dict, stats) where stats counts parsed instant
    events, synthesized job bars, debug_point events, and unhandled /
    unknown event names (regression anchors from
    tests/fixtures/FIXTURE-NOTES.md: 9,452 exported events — 6,020
    prefix-filtered + 2,575 debug_point + 857 bars — on the seed
    fixture).
    """
    events = []
    debug_points = 0
    unhandled_known = 0
    unknown = {}
    markers = []
    for line in lines:
        m = EVENT_RE.match(line)
        if not m:
            continue
        name = m.group("event")
        # trace-cmd 3.4.0 renders trace_marker writes as event
        # name 'print'; older stacks use 'tracing_mark_write'
        if name in ("tracing_mark_write", "print"):
            mm = MARKER_RE.search(m.group("rest"))
            if mm:
                markers.append((int(mm.group("wall")), int(mm.group("mono")),
                                int(float(m.group("ts")) * 1e9)))
            continue
        handled = (
            name.startswith("mbox_")
            or name.startswith("xdna_")
            or name == "amdxdna_debug_point"
        )
        if not handled:
            if name in KNOWN_EVENTS:
                unhandled_known += 1
            else:
                unknown[name] = unknown.get(name, 0) + 1
                if unknown[name] == 1:
                    print(
                        f"warning: unknown tracepoint '{name}' "
                        "(counted, not parsed)",
                        file=sys.stderr,
                    )
            continue
        comm, pid, cpu, ts = (
            m.group("comm"),
            int(m.group("pid")),
            int(m.group("cpu")),
            float(m.group("ts")),
        )
        args = parse_fields(m.group("rest"))
        if name == "mbox_irq_handle":
            # firmware IRQ on an idle core: give it its own lane
            tpid, ttid, tcomm = 0, -(cpu + 1), "fw-irq"
        elif name == "xdna_job":
            # attribute job kworkers to the owning hwctx pid (e.g. hwctx.200009.13)
            owner = int(args.get("hwctx", "0.0").split(".")[1]) if args.get(
                "hwctx", ""
            ).count(".") >= 2 else 0
            tpid, ttid, tcomm = owner, owner, comm
            args["owner_pid"] = owner
        elif name == "amdxdna_debug_point":
            dp = parse_debug_point(m.group("rest"))
            if dp is None:
                unknown[name] = unknown.get(name, 0) + 1
                continue
            debug_points += 1
            args.update(dp)
            tpid, ttid, tcomm = pid, pid, comm
        else:
            tpid, ttid, tcomm = pid, pid, comm
        events.append(
            {
                "name": name,
                "cat": "amdxdna",
                "ph": "i",  # instant event
                "ts": ts * 1_000_000,  # seconds -> microseconds
                "pid": tpid,
                "tid": ttid,
                "args": {"comm": tcomm, "cpu": cpu, **args},
            }
        )
    # attach process names so Perfetto renders lane labels
    # synthesize duration events for xdna_job: submit("sent to device")
    # until completion("signaling fence"), keyed by fence (ctx,seq)
    jobs = {}
    for e in events:
        a = e["args"]
        if e["name"] == "xdna_job" and "fence_ctx" in a:
            key = (a["fence_ctx"], a["fence_seqno"])
            if a["phase"] == "sent to device":
                jobs[key] = {"start": e["ts"], "args": a}
            elif a["phase"] == "signaling fence" and key in jobs:
                jobs[key]["end"] = e["ts"]
    bars = []
    for i, (key, j) in enumerate(sorted(jobs.items())):
        if "end" not in j:
            continue
        bars.append(
            {
                "name": "NPU job",
                "cat": "amdxdna",
                "ph": "X",
                "ts": j["start"],
                "dur": j["end"] - j["start"],
                "pid": j["args"].get("owner_pid", 0),
                "tid": 999000 + i % 64,
                "args": {
                    "comm": "npu-jobs",
                    "fence": str(key),
                    "hwctx": j["args"]["hwctx"],
                    "op": j["args"]["op"],
                },
            }
        )
    named = {}
    for e in events:
        named.setdefault((e["pid"], e["tid"]), e["args"]["comm"])
    meta = [
        {
            "name": "process_name",
            "ph": "M",
            "pid": pid,
            "tid": 0,
            "args": {"name": f"{comm}"},
        }
        for (pid, _tid), comm in named.items()
    ]
    stats = {
        "events": len(events),
        "job_bars": len(bars),
        "exported": len(events) + len(bars),
        "debug_point": debug_points,
        "unhandled_known": unhandled_known,
        "unknown": unknown,
        "markers": len(markers),
    }
    if len(markers) >= 2:
        # wall = ftrace_ts + offset_wall_ft; drift = CLOCK_MONOTONIC -
        # ftrace_clock (how far the trace clock lags monotonic)
        wall_offs = sorted(w - ts for w, _mono, ts in markers)
        drifts = sorted(mono - ts for _w, mono, ts in markers)
        n = len(wall_offs) // 2
        stats["clock_marker"] = {
            "offset_ns": wall_offs[n],
            "drift_ns": drifts[n],
            "ft_mono_ns": markers[0][2],
        }
    return {"traceEvents": events + bars + meta}, stats


def load_report_text(text):
    return parse_report(text.splitlines())


def dump(trace, fh):
    json.dump(trace, fh, separators=(",", ":"))
