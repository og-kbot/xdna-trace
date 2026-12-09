# What xdna-trace is, and what it is not

## The ecosystem problem

NPUs in laptops are underused not because the silicon is weak, but
because the tooling between the silicon and the developer barely
exists. GPUs earned nsys/ncu/Perfetto workflows over a decade; CPUs
have perf; the XDNA NPU in every Ryzen AI machine has nvtop counters
("is it busy?") and silence ("why is it busy, for whom, at what
cost?"). The insight this tool is built on: counters cannot answer
causality questions at any sampling rate — which request caused a
given job, what it cost, where the time went is information that
does not exist in counter interfaces. It exists in the mainline
driver's tracepoints, and nobody had packaged it into evidence.
Developers build applications for accelerators they can measure.

The audience is honestly small and specific: people building or
debugging NPU workloads on Ryzen AI (the Lemonade/FLM ecosystem
today), upstream maintainers who receive the resulting evidence, and
you, six months from now, when something regresses and you need to
know whether it was the workload, the driver, or the firmware. It is
not for Windows NPU users, other accelerator vendors, or anyone
wanting a live dashboard.

## One paragraph, for a developer deciding whether to install this:

> `xdna-trace` is a **profiler and evidence generator for the AMD XDNA
> NPU**. It captures the kernel-job and firmware-IPC events the
> mainline amdxdna driver exposes via its tracepoints, with
> microsecond timestamps, correlates them with the inference requests
> that caused them (single-runtime adapter; Lemonade first), and hands
> you a summary plus a Perfetto trace you can read in a browser and
> paste into a bug report. When something on the NPU is slow, stalled,
> or silent, it answers *why* — per job, per request — with artifacts.

## The layer map

| Layer | Question answered | Tool |
|-------|-------------------|------|
| Ambient awareness | "Is the NPU busy right now? Who's on it? Hot? How much memory?" | **nvtop** (fdinfo/sysfs/hwmon counters, live TUI — and it supports amdxdna) |
| Investigation & evidence | "Which request caused this? What did each job cost? Where did the time go?" | **xdna-trace** (this tool) |
| Continuous telemetry / regression gates | "Did tok/s regress between commits?" | benchmarks + fixtures in this repo (CI-able, headless) |

This tool does not compete in nvtop's lane; v1 explicitly excludes live
TUI views and power/temperature tiles (telemetry unreliable on 17f0;
that problem belongs to battery-discharge methodology, not to this
tracing tool).

## Why a developer installs this tool

1. **Post-mortem causality.** "FLM returned nothing" / "generation got
   slow at 14:32" → `xdna-trace record` around the incident → report
   shows job count, latency percentiles, lane concurrency, IRQ rates;
   Perfetto view shows exactly which request span the jobs belong to.
   Counters cannot do this at any sampling rate: the information
   (request↔job causality, per-job firmware IPC) does not exist in
   counter interfaces.
2. **Evidence for upstream.** Issues filed with a Perfetto trace and
   per-job numbers are likely get triaged and attention; issues filed with "it's slow" do not. This tool exists for testing and troubleshooting and because I couldn't find one.
3. **Regression gates.** Fixture corpus + paired tok/s benchmarks run
   headless in CI — a TUI monitor cannot gate a build.

## Explicitly non-goals

- **Not a monitor.** No continuous screen, no temperature/fan/clock
  tiles. Use nvtop for the glance; use xdna-trace when you need the
  autopsy.
- **Not a kernel change.** Userspace-only: reads amdxdna tracepoints
  that mainline already exposes. Works on the in-tree driver; nothing
  here requires out-of-tree modules.
- **Not engine-locked.** The correlation join layer consumes generic
  request spans (`pid/tid/start_ns/end_ns/request_id/label`); Lemonade
  is the first adapter. A second runtime adapter
  is welcome once a second consumer exists.
