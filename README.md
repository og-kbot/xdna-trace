# xdna-trace

**Status: frozen instrument (2026-12-29).** Development paused, not
abandoned — the tool is complete and working; the demand for its output
did not justify continued investment.

## Why this exists, and why it stopped

**The unique part:** as of the 2026-12-29 survey, xdna-trace is the
only tool that captures the amdxdna kernel's **ftrace tracepoint
stream**. Every existing XDNA monitor reads state — ioctls, sysfs, DRM
fdinfo, SMU metrics — and answers "how busy is the NPU right now, and
who owns it." Nothing else records the kernel's own job/IPC events with
microsecond brackets, pairs them by fence keys, joins them to HTTP
requests, decomposes a token into its constituent jobs, and integrates
a power sidecar into mJ/request. That is the difference between *how
busy* and *which job inside which token ate the time, and why* —
causal attribution rather than telemetry. The monitors are good at
their job; none of them does this one.

**Why development stopped anyway:** uniqueness of mechanism is not
demand for output. The field survey (docs/LANDSCAPE-XDNA-TOOLING.md)
found the visibility lane well covered, the vendor CLI shipped, and
energy-per-inference practice established — and, critically, none of
the open performance questions in the wild (the actionable issues in
the FastFlowLM tracker) were tracepoint-shaped. A frozen tool with a
unique mechanism and no queue of questions it alone can answer is the
correct resting state. This is what stopping early looks like when the
alternative is maintaining a differentiated tool nobody has asked to
use.

**What would revive it:** a tracepoint-shaped question — a driver or
runtime regression that counters cannot explain, a runtime change worth
before/after evidence, new silicon whose kernels need first-contact
capture, or any performance dispute where the existing monitors point
at busy% and the actual mechanism is invisible. The instrument is
complete: it needs a question, not development.

## What it does

Captures each amdxdna kernel job and firmware IPC event with
microsecond timestamps via ftrace tracepoints, correlates jobs to
requests parsed from Lemonade server journal lines, and reports
per-job latency, per-lane utilization, energy per request (mJ) and per
token, plus a Perfetto trace. Five commands:

```bash
sudo .venv/bin/xdna-trace doctor              # is this machine ready?
sudo .venv/bin/xdna-trace record [-- CMD]     # capture while a workload runs
xdna-trace report   [TRACE.json] [--phases] [--json]
xdna-trace correlate TRACE.json --journal F [--sse F]
sudo .ven/bin/xdna-trace recover              # only if a capture was interrupted
```

Requirements: Linux ≥ 6.14 with in-tree `amdxdna`, trace-cmd ≥ 3.4,
Python ≥ 3.12 (stdlib only), root for capture (tracefs is 0700).

## If you are looking for XDNA NPU tooling, the field now includes

- **lhl/amdtop** (112★) and **boxwrench/xdna-top** (41★) — live TUI monitors
- **xrt-smi** (AMD's official CLI: examine / validate / configure)
- **michael-greider/xdna-stat** — direct-ioctl monitor with firmware RTOS telemetry
- **maximpri/mlxtop** — "why is my local LLM slow" server-side top
- **AMD FastFlowLM** runtime and its open `flm-dev-kit` kernel sources

## Surviving measurement of record

`benchmarks/RESULTS.md` — FLM decode on Ryzen AI 350 (Krackan, XDNA2)
runs at the DRAM weight-streaming wall: R_agg 1.01–1.26 across two
models (qwen3.5-4b 14.7 tok/s, gemma3-1b 40.2 tok/s at ~50 GB/s
effective basis); tok/s ≈ BW/blob is a measured planning rule for the
FLM stack. Measured on FLM v1.0.16; v1.0.17 changed prefill, not
decode — re-verify against the runtime version before citing.

`docs/LANDSCAPE-XDNA-TOOLING.md` — surveyed landscape of the XDNA2
tooling field (2026-12-29) with query log. `docs/corpus/refs.bib` —
40-entry bibliography of the XDNA2 research corpus (papers, tools,
vendor docs) with local PDFs in `docs/corpus/pdf/`.

## Tests

Offline fixture suite, no hardware required: `python -m pytest tests/`.
Methodology for the measurements: `benchmarks/PROTOCOL.md` and
`benchmarks/REPRO-CPU.md`.
