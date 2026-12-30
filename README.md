# xdna-trace

**Status: frozen instrument (2026-12-29).** Not under active development.
Built as a profiler and evidence generator for the AMD XDNA NPU; the
surrounding research program concluded that the ecosystem's tooling gaps
this was built to fill are largely closed by other projects, so this is
preserved as a working tool and a measurement record rather than grown.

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
