# xdna-trace

Profiler and evidence generator for the AMD XDNA NPU. It captures
each kernel job and firmware IPC event with microsecond timestamps,
and correlate joins jobs to requests parsed from Lemonade server
journal lines (decode phase; single-runtime adapter). It reports
per-job latency, per-lane utilization, and per-request job counts,
tok/s and energy, as a summary and a Perfetto trace you can read in
a browser and paste into a bug report.

## Requirements

- Linux, kernel >= 6.14 with in-tree `amdxdna` driver and an AMD XDNA
  NPU (Ryzen AI). Other platforms: the parser/tests still run (fully
  offline fixture suite), but there is nothing to trace.
- `trace-cmd` >= 3.4 (tested with 3.4.0; `record` works around its
  SIGINT flush bug, see below).
- Python >= 3.12, stdlib only.
- Root required for `record` / `recover` (tracefs is
  mode 0700 `root:root` on most distros; the tool does NOT
  auto-escalate and fails fast with the command to re-run);
  `report` / `correlate` are post-processing and run unprivileged.

## Install

```bash
git clone https://github.com/og-kbot/xdna-trace
cd xdna-trace
python -m venv .venv && .venv/bin/pip install -e .
# or: pipx install .
```

## Usage

Five commands. Run `doctor` first. It names what is missing on your
system and how to fix it. `--json` output suits bug reports:

```bash
.venv/bin/xdna-trace doctor              # unprivileged: partial picture
sudo .venv/bin/xdna-trace doctor         # full picture (root: sensors + tracepoint fields)
sudo .venv/bin/xdna-trace record [--duration S | -- CMD...] [-o PREFIX]
.venv/bin/xdna-trace report  [TRACE.json] [--json] [--correlated MERGED.json] [--phases] [--model-meta FILE] [--model-blob-bytes N]
.venv/bin/xdna-trace correlate TRACE.json --journal FILE [--sse FILE ...] [-o OUT]
sudo .venv/bin/xdna-trace recover [STATE] [--reset] [--force]
```

### A typical session

```bash
sudo xdna-trace doctor                 # 0. is this machine ready?
sudo xdna-trace record -- <workload>   # 1. capture while the workload runs
xdna-trace report                      # 2. job counts, latency, lanes
xdna-trace correlate ...               # 3. tie jobs to the requests that caused them
sudo xdna-trace recover                # 4. only if something interrupted a capture
```

### `doctor`: pre-flight

Nine checks: kernel, tracefs, tracefs readability, tracepoint set,
accel device, trace-cmd, capture lock, sensors, Lemonade
reachability. It names what is missing and how to fix it. `--json`
output suits bug reports. Sensors and Lemonade are warn-level.
Any other failing check means capture cannot work here.

### `record`: capture

`record` enables the amdxdna tracepoints, runs your workload (or
waits `--duration` seconds), and writes `PREFIX.dat` (raw) plus
`PREFIX.json` (Chrome Trace, opens in ui.perfetto.dev). Default
`PREFIX` is `./xdna-trace-<timestamp>`.

Power and energy (v0.6+): `record` samples NPU power and clocks
every 250 ms via the driver's sensor ioctl, writing
`PREFIX.power.jsonl` (fixed interval; the file is not written if the
process is killed with SIGKILL). `correlate` discovers the sidecar
automatically and integrates power over each request span: mJ per
request and energy-per-token appear in the output when the sidecar is
present; absence is a note, not a failure. Energy figures use the
return-to-baseline boundary frozen in benchmarks/PROTOCOL.md (the
decay tail after decode is real energy; see PROTOCOL for the boundary
rule and its data). Power figures are single-host, driver-reported,
not metrology-validated.

```bash
# capture 10 seconds of whatever the NPU is doing
sudo xdna-trace record --duration 10

# capture exactly one workload: wrap it (recommended, the trace then
# covers the entire request, not a window you hope intersects it)
sudo xdna-trace record -o mytrace -- curl -s localhost:13305/v1/chat/completions \
    -d '{"model":"gemma3-1b-FLM","messages":[{"role":"user","content":"hi"}],"max_tokens":100}' \
    -H 'Content-Type: application/json'
```

Safety properties (tested):

- Privilege model: `record` requires root and never escalates on
  its own; without root it fails fast, printing the exact command to
  re-run. When invoked via sudo, your workload command runs with
  privileges dropped back to your user (only the tracer is
  privileged), and output files are chowned back to you.
- Global side effects: `record` enables the amdxdna tracepoint
  subsystem and runs `trace-cmd reset`, both system-wide ftrace
  state. If another tracer is active, this tool will disturb it.
  Tracepoint enable state is snapshotted and restored (see below);
  `trace-cmd reset` is not reversible by anyone.
- Tracepoint enable state is saved before capture and restored in a
  `finally` block, including SIGINT/SIGTERM and workload failure. If
  restore itself fails, the saved state is left in
  `PREFIX.tracepoint-state.txt` and `xdna-trace recover` can restore
  it later; `recover --reset` force-disables amdxdna tracepoints when
  no state file survives (e.g. after SIGKILL). `recover --force`
  proceeds when the capture lock is held by a capture you believe is
  dead.
- Capture uses `trace-cmd start -> workload -> stop -> extract`,
  never `trace-cmd record` + SIGINT; on trace-cmd 3.4.0 the latter
  yields multi-megabyte dat files with zero events. The `.dat` is
  durable from `extract` onward; a later parse failure cannot destroy
  evidence.
- Exit codes: `0` ok, `2` usage/no-root/drift, `3` trace-cmd
  failure, `4` zero amdxdna events (workload had no NPU activity),
  `130` SIGINT (128+signum), `143` SIGTERM, `N` workload's own rc.
  (`report` and `correlate` exit 1 on bad input; `doctor` exits 2
  when any check fails.)

### `report`: summarize

```bash
xdna-trace report mytrace.json          # newest ./xdna-trace-*.json if no arg
xdna-trace report mytrace.json --json   # same numbers, one JSON object
```

Example (real output, 1B model decode on a Ryzen AI 7 350).
Aggregate busy is the sum of job durations over the trace window and
can exceed 100% when hardware contexts overlap. The per-lane lines
below it are each capped at 100%:

```
Frame:              tool 0.10.x | kernel 6.14.5 | trace-cmd 3.4.0
                    NPU clk over window: p10/p50/p90 1261/1267/1267 MHz (484 sidecar samples)
NPU busy:           161.3%  (job run->signaling-fence pairs / window; aggregate, lanes below)
  lane hwctx.200001.15: 68.8%  (254 jobs)
  lane hwctx.200001.11: 28.3%  (127 jobs)
Jobs:               381  (dispatch 117.8/s)
Latency p50/p95/max 16.32 / 17.80 / 18.33 ms
Split (complete jobs): submit p50/max 0.023/0.071 ms
                       device p50/p95/max 15.70/17.76/18.15 ms
No-fence jobs:         2  (failed submit or trace truncation — indistinguishable)
Mailbox IRQ:        382            (1.00 per job)
Trace window:       3.235 s
Per-process:        flm-real-200002: 381 jobs, hwctx.200001.15 (254), hwctx.200001.11 (127)
```

The `Frame:` section (spec: docs/DESIGN.md §FRAME) discloses the capture
conditions every number below it sits in; aggregate busy can exceed
100% when hardware contexts overlap (the per-lane lines below are
interval-union per hwctx, each <=100%): tool/kernel/trace-cmd
versions, device identity (PCI id, firmware version), the tracepoints
enabled, the NPU clock distribution over the window (p10/p50/p90 from
the power sidecar — the fact that makes cross-run utilization
comparisons honest), and one fixed definitions line. It carries no
hostname or username. Pre-frame traces (tool < 0.10) disclose the
absence instead of backfilling.

- Aggregate busy may exceed 100%: it sums job durations over the
  window, and jobs overlap across hardware contexts. The
  per-lane lines (interval-union per hwctx, each <=100%) are the
  per-context utilization; their sum is the real device utilization
  ceiling.
- Latency is per-job (one decode token is several jobs),
  nearest-rank percentiles.
- With `sent to device` events in the trace, a split follows the
  latency line (spec: `docs/DESIGN.md §CAND1`): `Split (complete jobs):
  submit p50/max ... ms` is host submission cost (run→sent, the
  attempted-submit emission incl. error path) and `device
  p50/p95/max ... ms` is firmware+device life (sent→signaling fence,
  handler entry, not completion). `No-fence jobs: N (failed submit or
  trace truncation — indistinguishable)` counts run+sent jobs with no
  fence; a fence without sent-to-device is an `Anomaly jobs` count plus
  a note to report the trace. Both text and `--json` render the same
  `SPLIT_DEFINITIONS_NOTE`; `--json` adds a `split` object. Old traces
  with zero `sent to device` events omit the split with a disclosed
  note instead.
- Mailbox IRQ ~1.00/job is the firmware-IPC round trip per job.
- With a power sidecar present, a derived per-job energy median is
  appended (`Energy/job (derived) ... mJ`); it integrates only the
  jobs long enough to contain >= 2 samples, and prints how many.

#### `--model-meta`: metadata-driven bound classification (CAND-2)

`report --model-meta FILE [--model-blob-bytes N]` turns the capture into
a falsifiable memory-vs-compute verdict (spec: `docs/DESIGN.md §CAND2`,
amendment v1.1). The metadata file is an operator-supplied YAML subset:
top-level `model`, optional `clock_basis_hz`, `dram_bw_gbps`,
`model_blob_bytes`, and a `layers:` list of
`- {name: ..., m: ..., n: ..., k: ..., dtype_bytes: ..., count: ..., class: gemv|gemm|other}`
entries (`count:` is a positive per-token instance multiplicity,
default 1; blob gate and floors use Σ count·bytes). No YAML
dependency: anything outside that shape is refused with a one-line
error.

Text adds a `Bound` section after the split block; `--json` adds
`summary["bound"]`. Per-job durations are the de-queued execution
primitive `end_i - max(sent_i, end_prev_same_lane)` (never raw
sent→fence brackets, whose queue time double-counts pipelined jobs).
The primary verdict is the per-token aggregate
`R_agg = T_token / Σ_floors(full declared layer set, count-weighted)`.
`T_token` is source-labelled in both text and JSON
(`bound.t_token_source`, `bound.t_token_ms`) with priority: (a)
`telemetry` — Σ `decode_duration_s` / Σ `completion_tokens` over
correlated requests when every correlated request carries FLM usage
telemetry (`decode_duration_s` passed through by `correlate` from the
SSE usage chunk's `decoding_duration`); (b) `span-dequeued` — de-queued
correlated device time / Σ completion tokens, with `bound.t_token_note`
naming why telemetry was not used (per-capture downgrade: any request
missing telemetry downgrades the whole capture); (c) `span-raw` — prior
span behavior when there are no correlated completion tokens at all.
Pre-registered bands: H1 DRAM-bound / H2 compute-bound when
`R_agg ∈ [1.0, 1.5]` for the larger Σ floor; H3 when `R_agg > 2.0`;
otherwise unclassified. Without a token count the
bands and floors are printed and the verdict is withheld with the named
reason `no token count (pass --correlated with SSE)` (exit 0). The
optional `--fixed-overhead-us US` (non-negative) adds a fixed per-layer
term to both floors (off by default).

Per-band cluster→layer detail is secondary and only runs when the
structural gate passes (`jobs/token` on the dominant decode lane ≥
modeled layer instances/token); otherwise the output prints
`bundled: N jobs/token < M layers/token — per-layer matching not
applicable` and no layer identity is claimed. The greedy matcher no
longer force-matches distant clusters (unmatched layers are listed,
bounded with `and N more`). When a repeating serialization cycle is
detected, a `serialization:` line reports its cycle length in jobs and
submission stagger. The metadata file is copied verbatim into
`bound.model_meta`; all constants, sources, thresholds, capture-aware
H3 residual susceptibility lines (citing sidecar/clock/mbox/debug-point
counts actually present) and assumption lines ship in both text and
JSON.

Hard sanity gates refuse bad metadata with exit 1 and name the failing
gate (`[blob-size]`, `[layer-shape]`, `[dtype-bytes]`, `[layer-class]`,
`[layer-count]`, `[no-layers]`, `[layer-fields]`, `[layer-name]`,
`[model]`, `[clock-basis]`, `[dram-bw]`, `[fixed-overhead]`,
`metadata-syntax`): Σ(count·layer bytes) must fall within [0.5×, 1.5×]
of the model blob size, shapes must be positive integers,
`dtype_bytes > 0`, at least one layer, class in the allowed set. The
tok/s gate withholds the verdict ONLY when the observed rate is faster
than the floor by >2× (`observed/predicted > 2`, i.e. `R_agg < 0.5`,
`metadata suspect — bound claims withheld`, exit 0); an observed rate
slower than the floor is the valid H3 measurement and the verdict
stands.

Without `--model-meta`, output carries the note
`Bound: no model metadata supplied — bound classification unavailable
(--model-meta FILE)` and old traces/JSON are otherwise unchanged.

Example (format illustration; synthetic fixture values, not a capture):

```bash
xdna-trace report cand2-trace.json --model-meta cand2.meta.yaml --model-blob-bytes 3300000000 --correlated cand2.correlated.json
```

```
Bound (cand2-synthetic, meta supplied: cand2.meta.yaml):
  clusters: 3 (matched 3; unmatched 0)
  floors/token: DRAM 66.00 ms, compute 0.13 ms, binding 66.00 ms (count-weighted)
  R_agg: T_token 75.40 ms / sum_floors 66.00 ms = 1.14  (source: span-dequeued)
  T_token note: telemetry incomplete — missing decode_duration_s for req-1; using de-queued device time
  band    4.8 ms  ≈ layer_a   R_mem 1.20  R_comp 448.20  → DRAM-bound
  band   15.6 ms  ≈ layer_b   R_mem 1.30  R_comp 485.55  → DRAM-bound
  band   55.0 ms  ≈ layer_c   R_mem 1.10  R_comp 410.85  → DRAM-bound
  verdict: H1 (DRAM-bound) — R_agg 1.14
  tok/s: predicted 15.2 vs observed 12.5 (ratio 1.21; within gate)
  assumptions: BW 50 GB/s (LITERATURE [2] §5.2.1 effective DRAM BW ~50 GB/s (XDNA2, Ryzen AI 7 350))
               clocks: no sidecar clock samples — TOPS basis used uncorrected
               weights-read floor only, activations omitted (R biased down)
               ...
```

#### `--phases`: per-token job-phase decomposition (E4)

Opt-in analysis over the existing trace: decomposes decode-phase
jobs into per-token cycles and reports each cycle position's share
of time plus the firmware mailbox bracket share — where the time
inside a token goes (spec: `docs/DESIGN.md §E4`). Requires
`--correlated` (jobs/token is the E3 prerequisite); without it the
section is omitted with a note, exit code unchanged.

```bash
xdna-trace report gate.json --phases --correlated gate.correlated.json
xdna-trace report gate.json --phases --correlated gate.correlated.json --json
```

Example (abbreviated; numbers from the operator's qwen3.5-4b
30-request capture, shown as an illustration of the format):

```
Phase decomposition: mode ordinal-mod, k=3, jobs/token 3.35, 3523 tokens, 11802 decode jobs, purity 1.00
  pos 0: 3942 jobs, median 9.284 ms, 8.7% of cycle
  pos 1: 3930 jobs, median 41.194 ms, 38.3% of cycle
  pos 2: 3930 jobs, median 57.117 ms, 53.0% of cycle
  firmware bracket: median 9.259 ms, 12.0% of cycle, pairing temporal-nearest (channel), ambiguous 3930
  prefill rule: prefill burst exclusion per request span, gates in order: (1) op-purity gate (leading non-modal-op run, purity < 0.90); (2) lane-purity gate (leading non-modal-hwctx run when modal-lane fraction < 0.90 — real-capture shape: prefill on its own hwctx lane); (3) duration-cadence gate (leading jobs below half the window median). Failure modes, disclosed as mode label span-inclusive-ordinal when nothing is excluded: prefill sharing the decode lane and op is not detected; per-job duration scatter defeats gate 3
  dominance: position-2
```

- `mode` states how the window was cut: `ordinal-mod` (clean, or
  prefill burst excluded by the 90% purity gate) or
  `span-inclusive-ordinal` (a prefill burst was present but not
  excluded — disclosed, never hidden).
- Firmware pairing is temporal-nearest on channel (kernels >= 7.3.9
  dropped mbox id/opcode); an `ambiguous` count > 0 means the
  bracket share is contested and the `firmware` dominance verdict
  is withheld (`inconclusive`).
- `dominance` applies the pre-registered decision rule
  (spec §Decision rule): `position-N`, `firmware`, `uniform`, or
  `inconclusive`. E4 measures; it does not optimize.

### `correlate`: attribute jobs to requests

Joins a trace with request boundaries so the Perfetto view (and the
per-request table) shows which request drove which job bars. The
Lemonade adapter consumes the server's journal lines; an SSE workload
sidecar supplies token rates.

```bash
# 0. load a model into the Lemonade server (one-time per session)
curl -s 127.0.0.1:13305/api/v1/load -H 'Content-Type: application/json' \
    -d '{"model_name": "gemma3-1b-FLM"}'

# 1. capture with the request wrapped inside: the SSE stream itself
#    is the sidecar (curl -N saves raw `data:` lines; stream_options
#    asks Lemonade for the usage chunk with authoritative counts).
#    The JSON payload must stay on ONE line: a newline inside a JSON
#    string is invalid.
sudo .venv/bin/xdna-trace record -o gate -- curl -sN \
    127.0.0.1:13305/api/v1/chat/completions \
    -H 'Content-Type: application/json' \
    -d '{"model":"gemma3-1b-FLM","stream":true,"stream_options":{"include_usage":true},"messages":[{"role":"user","content":"Summarize what an NPU is in two sentences."}]}' \
    -o gen.jsonl

# 2. slice the journal for the same window
journalctl --user -u lemond --since "5 minutes ago" --no-pager \
    | grep -E "POST /api|Streaming completed" > journal.txt

# 3. join
xdna-trace correlate gate.json --journal journal.txt --sse gen.jsonl
```

Output:

```
req-1  6.34 s  368 jobs  33.7% lane-max  29.3 tok/s  p50 16.3 ms
merged: gate.correlated.json (clock offset 1796432955040128236 ns)
```

`gate.correlated.json` is a Chrome Trace with a `requests` track:
request spans as bars above the job bars. Open it at
<https://ui.perfetto.dev> (or `chrome://tracing`):

![xdna-trace correlated view in Perfetto](docs/images/perfetto-correlated-trace.png)

*(Captured 2026-12-05 on v0.8.0-era output; the correlate workflow is
unchanged. A refreshed capture is planned.)*

(1B decode: 667 NPU jobs attributed to one request: request span,
per-hwctx job lanes, and userspace dispatch events in one view.)

Requests whose span fell outside the trace window report `0 jobs`.
That is non-coverage, not fabricated attribution.

- Wall-clock (journal) to monotonic (trace) conversion uses the clock
  offset `record` embeds in the JSON. Old traces without the offset
  are refused.
- Span semantics: lemond logs `POST ... - Streaming` when streaming
  begins (after prompt processing), so a request span covers decode
  only. Prefill jobs run before the span opens and are not attributed
  to it; they still appear in `report`'s whole-window numbers. That
  is why `report` p50 (all jobs) and `correlate` p50 (decode jobs)
  can differ.
- lemond logs carry no request IDs; v1 synthesizes sequence numbers
  (`req-1`, `req-2`, ... in log order).
- `--sse` is repeatable; sidecars are assigned to requests in journal
  order.
- If the SSE stream has no usage chunk, `correlate` falls back to
  counting content chunks.

### `recover`: restore tracepoint state

Restores amdxdna tracepoint enable state from a `record` state file
(`PREFIX.tracepoint-state.txt`). Use it when a capture was interrupted
and tracepoints were left enabled. `--reset` force-disables all
amdxdna tracepoints when no state file survives (e.g. after SIGKILL).
`--force` proceeds when `/run/xdna-trace.lock` is held by a capture
you believe is dead. Healthy captures restore their own state; you
should only need this after a crash.

## The evidence workflow

1. Something is wrong: a generation stalls, "server returned
   nothing", decode is slow today.
2. `sudo xdna-trace record -- <repro>` then `report`: job count,
   latency distribution, lane concurrency, IRQ rate.
3. `correlate`: which request, and its tok/s vs. its jobs.
4. Attach the JSON to the GitHub issue. Issues filed with a trace
   and per-job numbers are more likely to be triaged than "it's
   slow" reports.

## Measured results

Tracing overhead (paired tracing-off/on runs, one host):
+0.38% tok/s on a warm micro-benchmark (positive = tracing faster);
-0.36% tok/s under a real mixed workload; both within noise. Details
in [benchmarks/RESULTS.md](benchmarks/RESULTS.md).

Backend comparison (one host, one model per workload class, planes
labeled): summarization/decode-bound, the NPU is 8.0x less energy
than CPU per task at the frozen boundary; the iGPU is a measured
negative (+56% package energy vs CPU). Embeddings/prefill-bound,
the iGPU is 2.6x less energy than CPU and ~3x faster; the NPU is
cheapest but equivalence-flagged (cross-quant cosine gate FAIL).
Full matrix, caveats, and reproducibility ledger:
[benchmarks/RESULTS.md](benchmarks/RESULTS.md) and
[docs/ROUTING.md](docs/ROUTING.md). The pre-2026-12-12 "9.6x"
headline is superseded there (cold-start outlier in its median).

Scope of all numbers in this repo: one host (Ryzen AI 7 350),
one model per workload class, three trials per cell, and the NPU
plane is not like-for-like with the CPU/iGPU plane. See
[docs/ROUTING.md](docs/ROUTING.md) for the full statement.

## Privacy

Traces and reports contain identifiers from your machine: process
names and PIDs, hwctx instance IDs (which embed the submitting
process's PID), model names, and kernel version. SSE sidecars
carry model responses (completion deltas), not prompts; the merged
JSON stores token counts, not content. Nothing is sent anywhere by
the tool itself, but attaching captures to a public issue
publishes that data. Prefer `report` output (smaller, less
identifying) over raw traces.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e .[dev]
.venv/bin/pytest          # 181 tests collected, fully offline
```

The test suite runs against a fixture corpus (`tests/fixtures/`):
captured `trace-cmd report` output with regression-anchored event
counts, so parser and report behavior are verifiable with no root,
no `/sys/kernel/tracing`, no `/dev/accel*`, and no NPU. CI runs the same suite.

## Background and non-goals

The ecosystem problem. NPUs in laptops are underused for two
reasons. First, the useful range of the silicon today is narrow:
small continuous models. This project's measurements show
decode-bound work winning on the NPU, while its embedding-class
result fails the equivalence gate, and the NPU runtime serializes
concurrent requests. Second, the tooling to map even that range
barely exists. GPUs evolved nsys/ncu/Perfetto workflows over a
decade, and CPUs have perf. The XDNA NPU has nvtop counters ("is it
busy?") and nothing that answers "why is it busy, for whom, at what
cost?" Counter interfaces do not record request-to-job causality.
That data exists in the driver's tracepoints, and this tool turns it
into evidence.

Who this is for. People building or debugging NPU workloads on
Ryzen AI (the Lemonade/FLM ecosystem today), upstream maintainers
who receive the resulting evidence, and the maintainer of this
repo, six months from now, when a workload regresses and the
question is whether it was the workload, the driver, or the
firmware. Installs are triggered by a maintainer on a
FastFlowLM/Lemonade or amdxdna issue asking for a trace, by the
author's own workload regressing, or by a search for amdxdna
request-level evidence.

The layer map:

| Layer | Question answered | Tool |
|-------|-------------------|------|
| Ambient awareness | "Is the NPU busy right now? Hot? Memory?" | **nvtop** (live TUI) |
| Investigation & evidence | "Which request caused this? What did each job cost?" | **xdna-trace** (this tool) |
| Regression gates | "Did tok/s regress between commits?" | benchmarks + fixtures in this repo |

Non-goals:

- Not a monitor. No continuous screen, no temperature/fan/clock
  tiles. Power is per-capture evidence, never a live view.
- Not a kernel change. Userspace only; reads tracepoints the
  mainline driver already exposes.
- Not engine-locked. The correlation join layer consumes
  generic request spans (`pid/start_ns/end_ns/request_id/label`); Lemonade is the first adapter. A second adapter is
  welcome once a second consumer exists. The contract: produce
  CLOCK_REALTIME-nanosecond spans (or carry an explicit UTC
  offset, or refuse). Fail on malformed input with a one-line
  actionable error. Document what your parser refuses.
- Adjacent tools: [xdna-prof](https://github.com/ZhongYic00/xdna-prof)
  does static-schedule, VLIW and roofline analysis for XDNA2
  kernels, a kernel/scheduling-level view. It does not tie jobs
  to inference requests. This tool fills that causality gap.
- In use: a documentation patch for the amdxdna driver,
  prepared with evidence this tool generated, is under review on
  dri-devel (submitted 2026-12-12; thread:
  https://lore.kernel.org/dri-devel/sashiko-outbox-273738@kernel.org/).
  Status: under review, not accepted. Shepherding per
  `docs/VISION.md` triage (2026-12-21): light-touch, one ping
  mid-January if silent, then close.

Join semantics (the contract the code implements):

- A `xdna_job` event is claimed by a request span when the event's
  timestamp falls inside the span. There is no pid filter at join
  time, so a span claims jobs of every process in its window. The
  span's `pid` is the serving process and becomes the request
  lane's pid in Perfetto.
- The timezone policy "refuse, don't guess" is implemented in
  `record` (embeds the host's UTC offset in the trace) and in
  `correlate` (refuses a journal/trace clock-offset mismatch).
  There is no per-adapter refusal API. An adapter that derives
  spans from naive local timestamps inherits the hazard and must
  carry an explicit offset itself.
- A request span covers decode only (lemond logs the start of
  streaming after prompt processing); prefill jobs stay in
  `report`'s whole-window numbers.

## Pointers

- [docs/ROUTING.md](docs/ROUTING.md): the measured answer to
  "should this workload run on the NPU?"
- [benchmarks/README.md](benchmarks/README.md): the measurement
  harness, script by script.
- [benchmarks/RESULTS.md](benchmarks/RESULTS.md): measured results
  with methodology and caveats.
- [SECURITY.md](SECURITY.md): trust model, privilege drop, known
  limitations. [CHANGELOG.md](CHANGELOG.md): release history.

## License

MIT. See [LICENSE](LICENSE).
