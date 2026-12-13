# POSITIONING — deeper background

README.md is the operating manual. This document is the background:
why the tool exists, what it refuses to be, and the contracts around
it. Nothing here is needed to run the tool.

## The ecosystem problem

NPUs in laptops are underused for two stacked reasons: the useful
range of the silicon today is narrow (small continuous models; this
project's own measurements show decode-bound work winning on the NPU
while embedding-class work does not, and the current NPU runtime
serializes concurrent requests), and the tooling to map even that
narrow range barely exists. GPUs evolved nsys/ncu/Perfetto workflows
over a decade; CPUs have perf; the XDNA NPU in every Ryzen AI machine
has nvtop counters ("is it busy?") and nothing that answers "why is
it busy, for whom, at what cost?". Counter interfaces do not record
request-to-job causality: which request caused a given job, what it
cost, and where the time went are not answerable by sampling counters
faster. This data does exist in the mainline driver's tracepoints; at
the time of writing, no packaged userspace tool turns it into
evidence (see the adjacent-tools note below). Applications built on
NPUs need that evidence to be measurable and debuggable.

## Who this is for

People building or debugging NPU workloads on Ryzen AI (the
Lemonade/FLM ecosystem today), upstream maintainers who receive the
resulting evidence, and the maintainer of this repo, six months from
now, when a workload running against the NPU regresses and the
question is whether it was the workload, the driver, or the firmware.
Not for Windows NPU users, other accelerator vendors, or anyone
wanting a live dashboard. What triggers a install in practice: a
maintainer on a FastFlowLM/Lemonade or amdxdna issue asks for a
trace; the author's own workload regresses; someone searches for
amdxdna request-level evidence. The audience is small; the triggers
are named so you can tell whether you are in it.

## The layer map

| Layer | Question answered | Tool |
|-------|-------------------|------|
| Ambient awareness | "Is the NPU busy right now? Who's on it? Hot? How much memory?" | **nvtop** (fdinfo/sysfs/hwmon counters, live TUI; it supports amdxdna) |
| Investigation & evidence | "Which request caused this? What did each job cost? Where did the time go?" | **xdna-trace** (this tool) |
| Continuous telemetry / regression gates | "Did tok/s regress between commits?" | benchmarks + fixtures in this repo (CI-able, headless) |

This tool does not compete in nvtop's lane; it excludes live TUI
views and temperature/fan tiles. Power and clocks are captured only
as evidence (a sidecar sampled during `record`, integrated per
request by `correlate`), never as a live tile. Absolute power values
on 17f0 are driver-reported and can read 0 mW when gated; deltas
within a capture are trustworthy, absolutes are not.

## Why a developer installs this tool

1. **Post-mortem causality.** "FLM returned nothing" / "generation
   got slow at 14:32": run `xdna-trace record` around the incident;
   the report shows job count, latency percentiles, lane concurrency,
   IRQ rates, and the Perfetto view shows which request span the jobs
   belong to. Counters cannot do this at any sampling rate: the
   information (request-to-job causality, per-job firmware IPC) does
   not exist in counter interfaces.
2. **Evidence for upstream.** Issues filed with a Perfetto trace and
   per-job numbers are more likely to be triaged than reports that
   only say "it's slow". This tool exists for testing and
   troubleshooting, and because no equivalent tool could be found.
   - In use: a documentation patch for the amdxdna driver, prepared
     with evidence this tool generated, is under review on dri-devel
     (submitted 2026-12-12; lore thread:
     https://lore.kernel.org/dri-devel/ , search amdxdna doc patch,
     2026-12). Status stated as review, not acceptance; this entry
     updates when it lands.
3. **Regression gates.** Fixture corpus + paired tok/s benchmarks run
   headless in CI. A TUI monitor cannot gate a build.

## Explicitly non-goals

- **Not a monitor.** No continuous screen, no temperature/fan/clock
  tiles. Power is per-capture evidence (sidecar + per-request
  integration), not a live view.
- **Not a kernel change.** It runs in userspace only: reads amdxdna
  tracepoints that mainline already exposes. Works on the in-tree
  driver; nothing in this tool requires out-of-tree modules.
- **Not engine-locked.** The correlation join layer consumes generic
  request spans (`pid/tid/start_ns/end_ns/request_id/label`);
  Lemonade is the first adapter. A second runtime adapter is welcome
  once a second consumer exists.

## Adjacent tools

[xdna-prof](https://github.com/ZhongYic00/xdna-prof) does
static-schedule, VLIW and roofline analysis plus stream tracing for
XDNA2 kernels: a kernel/scheduling-level view. It does not tie jobs
to inference requests or price them per request; that causality layer
is the gap this tool fills.

## Writing a second adapter

The correlation join layer (`spans.py`) is protocol-neutral. The
Lemonade journal adapter (`adapters/lemonade_journal.py`) is the
first consumer; this section is the contract a second adapter must
satisfy.

### 1. Produce `RequestSpan`s

```python
from xdna_trace.spans import RequestSpan
RequestSpan(pid, tid, start_ns, end_ns, request_id, label)
```

`start_ns`/`end_ns` are CLOCK_REALTIME nanoseconds (wall time); the
join layer converts them to monotonic using the trace's clock
metadata. `pid` is the serving process's pid (becomes the request
lane's pid in Perfetto). `request_id` is synthesized by the adapter
(req-1, req-2, ...); `label` is free-form.

### 2. Sources of wall time, and the TZ rule

Any adapter that derives spans from naive local timestamps (app logs,
journald output without explicit offsets) inherits the
silent-wrong-answer hazard: parsing them under a different timezone
than the one they were written in produces spans that are plausible
but wrong. xdna-trace's policy is refuse, don't guess: `record`
embeds the capture host's UTC offset and zone identity in the trace
JSON, and the join layer refuses journals whose source cannot be
pinned to a zone. Your adapter should do the same: carry an explicit
offset, or refuse.

### 3. The join rule

A request span claims a job when the job's monotonic timestamp falls
inside the span and the job's owning process matches the span's
`serving pid`. Jobs outside every span stay in `report`'s
whole-window numbers; nothing is dropped, nothing is force-fitted.

### 4. Timezone identity, not just offset

An offset alone is ambiguous across DST boundaries. Adapters that
read journald output should capture the producing host's timezone
identity alongside the offset, as the Lemonade journal adapter does.

### 5. Failure behavior

Follow the house rule: on malformed or ambiguous input, fail with a
one-line actionable error (rc 1), never a traceback, never a guess.
Known-ambiguous cases (e.g. interleaved concurrent requests in a
sequential-log parser) are refused, not silently mis-joined;
documenting the refusal is part of the adapter, not a defect.
