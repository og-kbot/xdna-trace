# What xdna-trace is, and what it is not

The measured routing table from this instrument:
[docs/ROUTING.md](ROUTING.md).

## The ecosystem problem

NPUs in laptops are underused for two stacked reasons: the useful
range of the silicon today is narrow (small continuous models;
this project's own measurements show decode-bound work winning on
the NPU while embedding-class work does not, and the current NPU
runtime serializes concurrent requests), and the tooling to map
even that narrow range barely exists. GPUs evolved nsys/ncu/
Perfetto workflows over a decade; CPUs have perf; the XDNA NPU in
every Ryzen AI machine has nvtop counters ("is it busy?") and
nothing that answers "why is it busy, for whom, at what cost?".
Counter interfaces do not record request-to-job causality: which
request caused a given job, what it cost, and where the time went
are not answerable by sampling counters faster. This data does
exist in the mainline driver's tracepoints; at the time of
writing, no packaged userspace tool turns it into evidence (see
the adjacent-tools note below). Applications built on NPUs need
that evidence to be measurable and debuggable.

**Adjacent tools, for honesty's sake.** [xdna-prof]
(https://github.com/ZhongYic00/xdna-prof) does static-schedule,
VLIW and roofline analysis plus stream tracing for XDNA2 kernels —
a kernel/scheduling-level view. It does not tie jobs to inference
requests or price them per request; that causality layer is the
gap this tool fills.

## Who is this for?

The audience is honestly small and specific: people building or
debugging NPU workloads on Ryzen AI (the Lemonade/FLM ecosystem
today), upstream maintainers who receive the resulting evidence, and the
maintainer of this repo, six months from now, when a
workload running against the NPU regresses and the question is
whether it was the workload, the driver, or the firmware. It is
not for Windows NPU users, other accelerator vendors, or anyone
wanting a live dashboard.

## One paragraph, for a developer deciding whether to install this:

> `xdna-trace` is a **profiler and evidence generator for the AMD XDNA
> NPU**. It captures the kernel-job and firmware-IPC events the
> mainline amdxdna driver exposes via its tracepoints, with
> microsecond timestamps, correlates them with the inference requests
> that caused them (single-runtime adapter; Lemonade first), and produces a summary plus a Perfetto trace that can be read in a browser and
> paste into a bug report. When something on the NPU is slow, stalled,
> or silent, it answers *why* — per job, per request — with artifacts.

## The layer map

| Layer | Question answered | Tool |
|-------|-------------------|------|
| Ambient awareness | "Is the NPU busy right now? Who's on it? Hot? How much memory?" | **nvtop** (fdinfo/sysfs/hwmon counters, live TUI — and it supports amdxdna) |
| Investigation & evidence | "Which request caused this? What did each job cost? Where did the time go?" | **xdna-trace** (this tool) |
| Continuous telemetry / regression gates | "Did tok/s regress between commits?" | benchmarks + fixtures in this repo (CI-able, headless) |

This tool does not compete in nvtop's lane; it explicitly excludes live
TUI views and temperature/fan tiles. Power and clocks are captured
only as *evidence* (a sidecar sampled during `record`, integrated
per request by `correlate`) — never as a live tile. Absolute power
values on 17f0 are driver-reported and can read 0 mW when gated;
deltas within a capture are trustworthy, absolutes are not.

## Why a developer installs this tool

1. **Post-mortem causality.** "FLM returned nothing" / "generation got
   slow at 14:32" → `xdna-trace record` around the incident → report
   shows job count, latency percentiles, lane concurrency, IRQ rates;
   Perfetto view shows exactly which request span the jobs belong to.
   Counters cannot do this at any sampling rate: the information
   (request↔job causality, per-job firmware IPC) does not exist in
   counter interfaces.
2. **Evidence for upstream.** Issues filed with a Perfetto trace and
   per-job numbers are more likely to get triaged and attention;
   issues filed with "it's slow" are not. This tool exists for
   testing and troubleshooting, and because no equivalent tool
   could be found.
   - In use: a documentation patch for the amdxdna driver,
     prepared with evidence this tool generated, is under review
     on dri-devel (submitted 2026-12-12; lore thread:
     https://lore.kernel.org/dri-devel/ — search amdxdna doc
     patch, 2026-12). Status stated as review, not acceptance;
     this entry updates when it lands.
3. **Regression gates.** Fixture corpus + paired tok/s benchmarks run
   headless in CI — a TUI monitor cannot gate a build.

## Explicitly non-goals

- **Not a monitor.** No continuous screen, no temperature/fan/clock
  tiles. Power is per-capture evidence (sidecar + per-request
  integration), not a live view. I use nvtop for an overall glance;
  I use xdna-trace when I need to autopsy.
- **Not a kernel change.** It runs in userspace only: reads amdxdna tracepoints
  that mainline already exposes. Works on the in-tree driver; nothing
  in this tool requires out-of-tree modules.
- **Not engine-locked.** The correlation join layer consumes generic
  request spans (`pid/tid/start_ns/end_ns/request_id/label`); Lemonade
  is the first adapter. A second runtime adapter
  is welcome once a second consumer exists.
