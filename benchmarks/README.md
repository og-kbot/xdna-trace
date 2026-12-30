# Benchmarks harness

The scripts that produced the numbers in
[RESULTS.md](RESULTS.md). They assume the author's host: a Ryzen
AI 7 350, Lemonade on 127.0.0.1:13305, `gemma3-1b-FLM` and
`qwen3-it-4b-FLM`, RAPL package-0, and llama.cpp builds at paths
set in `embed-servers.sh`. Running them elsewhere requires
editing those paths and re-validating pins. See
[PROTOCOL-COMPARISON.md](PROTOCOL-COMPARISON.md) before trusting
any number you produce.

## What each script is for

| Script | Purpose | Entry |
|---|---|---|
| `overhead.py` | Tracing-overhead check: alternates tracing off/on for a fixed streaming prompt, reports tok/s delta vs threshold | main README, "Overhead & benchmarks" |
| `bench_matrix.py` | Runs `xdna-trace record` + `correlate` across 2 models x 3 workload classes; writes `cells.json` and `RESULTS-draft.md` | `sudo python benchmarks/bench_matrix.py --runs 3` |
| `bench_lowbit.py` | D2 low-bit transcode vs NPU-idle harness: catalog/host headroom preflight, load-footprint check, decode/prefill captures with >=4 Hz CPU/PSI/swap covariates aligned to trace clock, pre-registered interpretation rules, same-session Q4_K contrast arm | `sudo python benchmarks/bench_lowbit.py --outdir runs/d2-lowbit-<date>-inkling` |
| `cpu_baseline.py` | Energy per task from RAPL package-0 (llama.cpp CPU), wrap-aware deltas, warmup trial, per-trial machine-state records | commands in [REPRO-CPU.md](REPRO-CPU.md) |
| `igpu_baseline.py` | Same discipline on a llama.cpp Vulkan server (iGPU), pinned versions recorded | [REPRO-CPU.md](REPRO-CPU.md) |
| `embed_baseline.py` | J/doc and docs/s at batch 1/4/8; `--backend {cpu,igpu,npu}`; cosine spot-check across backends; NPU backend uses the driver power sidecar | [REPRO-CPU.md](REPRO-CPU.md) |
| `embed-servers.sh` | Starts/stops the llama.cpp servers for the baselines. Paths are host-specific — edit before use | `embed-servers.sh {cpu,igpu}` |
| `sensor_spike.py` | Pre-registered check that driver power readings (QUERY_SENSORS) reflect load (decode vs idle, RAPL comparison). Validates the power sidecar | `sudo python benchmarks/sensor_spike.py` |
| `busy_gate.py` | Pre-registered check on whether sensor column utilization scales with batch. It did not; busy % stays out of analysis | `python benchmarks/busy_gate.py` |
| `pm_stress.py` | Bug-repro driver: churns short-lived clients with idle gaps that force driver autosuspend, kills some mid-stream. Targets amd/xdna-driver PM-resume bugs #1566 and #1766/#1780. Run under `sudo xdna-trace record -- ./benchmarks/pm_stress.py` to trace any failure | see `--help` |

## Conventions

- Warmup trial 0 is discarded in the baselines.
- Energy units: per-item figures are J/task, J/doc, J/tok (or
  mJ/...); kJ appears only as per-1k-docs or per-100-tasks fleet
  totals.
- The NPU measurement plane (amdxdna driver) is not like-for-like
  with CPU/iGPU (RAPL package-0); every comparison states which
  boundary and plane it uses.

`bench_matrix.py` reads the system journal
(`journalctl -t lemond`). `correlate` documents the user journal
(`journalctl --user -u lemond`). Pass the right source for what
you are running.
