# xdna-trace

[![CI](https://github.com/og-kbot/xdna-trace/actions/workflows/ci.yml/badge.svg)](https://github.com/og-kbot/xdna-trace/actions/workflows/ci.yml)

> `xdna-trace` is a **profiler and evidence generator for the AMD XDNA
> NPU**. It captures each kernel job and firmware IPC event with
> microsecond timestamps, and `correlate` joins jobs to requests parsed
> from Lemonade server journal lines (decode phase; single-runtime
> adapter). It reports per-job latency, per-lane utilization, and
> per-request job counts, tok/s and energy — as a summary and a
> Perfetto trace you can read in a browser and paste into a bug
> report.

## Where this fits (and where it doesn't)

The XDNA NPU in every Ryzen AI machine exposes live counters but no
profiling workflow: nothing ties a firmware job to the request that
caused it or states what a job cost. xdna-trace is an observation
layer over the driver's tracepoints that produces that evidence in a
form usable for upstream reports. Who installs this in practice,
and what triggers it: a maintainer on a FastFlowLM/Lemonade or
amdxdna issue asks for a trace; the author's own workload
regresses; someone searches for amdxdna request-level evidence
("amdxdna perfetto"). The audience is small — the triggers are
named so you can tell whether you are in it. Full reasoning in
[docs/POSITIONING.md](docs/POSITIONING.md).

Three layers: nvtop for ambient awareness ("is it busy?"), xdna-trace
for investigation and evidence ("which request caused this, at what
cost?"), benchmarks + fixtures for regression gates. Not a monitor
(no live screen, no temperature/fan tiles — power is per-capture
evidence, not a live view), not a kernel change (userspace-only),
not engine-locked (generic request spans; Lemonade first adapter).
Full layer map and non-goals: [docs/POSITIONING.md](docs/POSITIONING.md).

Measured tracing overhead: indistinguishable from zero on real
workloads — interleaved traced/untraced paired runs (3 rounds, p8k
prompt + 128-token decode) measured the traced path at -0.36%
tok/s vs untraced (negative = tracing slightly slower), within
noise; a paired micro-benchmark measured +0.38% tok/s
(see [benchmarks/RESULTS.md](benchmarks/RESULTS.md)). Both are
single-host indications on one machine, not universal claims.

## Requirements

- Linux, kernel ≥ 6.14 with in-tree `amdxdna` driver and an AMD XDNA
  NPU (Ryzen AI). Other platforms: the parser/tests still run (fully
  offline fixture suite), but there is nothing to trace.
- `trace-cmd` ≥ 3.4 (tested with 3.4.0; `record` works around its
  SIGINT flush bug, see below).
- Python ≥ 3.12, stdlib only.
- Root required for `record` / `probe` / `recover` (tracefs is
  mode 0700 `root:root` on most distros — v0.3.1 does NOT
  auto-escalate; it fails fast with the command to re-run);
  `report` / `correlate` are post-processing and run unprivileged.

## Install

```bash
git clone https://github.com/og-kbot/xdna-trace
cd xdna-trace
python -m venv .venv && .venv/bin/pip install -e .
# or: pipx install .
```

**Note on `sudo`:** `record`, `probe`, and `recover` run against tracefs
(`/sys/kernel/tracing`), which is mode 0700 `root:root` on most
distros — so those commands need root regardless of the driver's
capabilities. A tracepoint set that can't be read is reported as a
permission error with the sudo hint, never misdiagnosed as a missing
driver. `report` and `correlate` are post-processing and run fine
unprivileged.

## Usage

Six commands. Run `doctor` first: it names what is missing on your
system and how to fix it (`--json` output is good for bug reports):

```bash
.venv/bin/xdna-trace doctor              # unprivileged: partial picture
sudo .venv/bin/xdna-trace doctor         # full picture incl. sensor probe
sudo .venv/bin/xdna-trace probe          # tracepoint detail (root-only tracefs)
sudo .venv/bin/xdna-trace record [--duration S | -- CMD...] [-o PREFIX]
.venv/bin/xdna-trace report  [TRACE.json] [--json] [--correlated MERGED.json]
.venv/bin/xdna-trace correlate TRACE.json --journal FILE [--sse FILE ...] [-o OUT]
sudo .venv/bin/xdna-trace recover [STATE] [--reset] [--force]
```

### `record` — capture

`record` enables the amdxdna tracepoints, runs your workload (or
waits `--duration` seconds), and writes `PREFIX.dat` (raw) plus
`PREFIX.json` (Chrome Trace, opens in ui.perfetto.dev). Default
`PREFIX` is `./xdna-trace-<timestamp>`.

**Energy (v0.6+):** `record` also samples NPU power and clocks every
250 ms via the driver's sensor ioctl, writing `PREFIX.power.jsonl`
(the interval is fixed; the file is not written if the process is
killed with SIGKILL). `correlate` discovers that sidecar
automatically and integrates power
over each request span: mJ per request and energy-per-token appear in
the output when the sidecar is present; absence is a note, not a
failure. Energy figures use the **return-to-baseline boundary**
frozen in benchmarks/PROTOCOL.md (the decay tail after decode is real
energy — see PROTOCOL for the boundary rule and its data). Power
figures are single-host, driver-reported, not metrology-validated.

```bash
# capture 10 seconds of whatever the NPU is doing
sudo xdna-trace record --duration 10

# capture exactly one workload: wrap it (recommended — the trace then
# covers the entire request, not a window you hope intersects it)
sudo xdna-trace record -o mytrace -- curl -s localhost:13305/v1/chat/completions \
    -d '{"model":"gemma3-1b-FLM","messages":[{"role":"user","content":"hi"}],"max_tokens":100}' \
    -H 'Content-Type: application/json'
```

Safety properties (tested):

- **Privilege model:** `record` requires root and never escalates on
  its own — run it as `sudo xdna-trace record ...` (without root it
  fails fast, printing the exact command to re-run). When invoked
  via sudo, your **workload command runs with privileges dropped
  back to your user** — only the tracer is privileged — and output
  files are chowned back to you, so no root-owned files land in your
  workspace.
- **Global side effects, stated plainly:** `record` enables the
  amdxdna tracepoint subsystem and runs `trace-cmd reset`, both of
  which are system-wide ftrace state. If another tracer is active on
  the machine, this tool will disturb it. Tracepoint enable state is
  snapshotted and restored (see below); `trace-cmd reset` is not
  reversible by anyone.
- Tracepoint enable state is saved before capture and restored in a
  `finally` — including SIGINT/SIGTERM and workload failure. If
  restore itself fails, the saved state is left in
  `PREFIX.tracepoint-state.txt` and `xdna-trace recover` can restore
  it later; `recover --reset` force-disables amdxdna tracepoints when
  no state file survives (e.g. after SIGKILL).
- Signals are handled without raising out of subprocess internals:
  SIGINT/SIGTERM set a flag and are forwarded to the active child
  (workload or trace-cmd); capture unwinds through the same restore
  path as every other exit.
- Capture uses `trace-cmd start → workload → stop → extract`, never
  `trace-cmd record` + SIGINT — on trace-cmd 3.4.0 the latter yields
  multi-megabyte dat files with zero events. The `.dat` is durable
  from `extract` onward; a later parse failure can't destroy
  evidence.
- Exit codes: `0` ok · `2` usage/no-root/drift · `3` trace-cmd
  failure · `4` zero amdxdna events (workload had no NPU activity) ·
  `130` SIGINT (128+signum) · `143` SIGTERM · `N` workload's own rc.

### `report` — summarize

```bash
xdna-trace report mytrace.json          # newest ./xdna-trace-*.json if no arg
xdna-trace report mytrace.json --json   # same numbers, one JSON object
```

Example (real output, 1B model decode on a Ryzen AI 7 350):

```
NPU busy:           161.3%  (job run->signaling-fence pairs / window; aggregate, lanes below)
  lane hwctx.200001.15: 68.8%  (254 jobs)
  lane hwctx.200001.11: 28.3%  (127 jobs)
Jobs:               381  (dispatch 117.8/s)
Latency p50/p95/max 16.32 / 17.80 / 18.33 ms
Mailbox IRQ:        382            (1.00 per job)
Trace window:       3.235 s
Per-process:        flm-real-200002: 381 jobs, hwctx.200001.15 (254), hwctx.200001.11 (127)
```

Reading it:

- **Aggregate busy may exceed 100%** — it is the sum of job
  durations over the window; jobs genuinely overlap across hardware
  contexts. The **per-lane lines** (interval-union per hwctx, each
  ≤100%) are the honest per-context utilization; their sum is the
  real device utilization ceiling.
- **Latency** is per-job (one decode token is several jobs), nearest-
  rank percentiles.
- **Mailbox IRQ ≈ 1.00/job** is the firmware-IPC round trip per job.

### `correlate` — attribute jobs to requests

Joins a trace with request boundaries so the Perfetto view (and the
per-request table) shows *which request* drove which job bars. The
Lemonade adapter consumes the server's journal lines; an SSE workload
sidecar supplies token rates.

```bash
# 0. load a model into the Lemonade server (one-time per session)
curl -s 127.0.0.1:13305/api/v1/load -H 'Content-Type: application/json' \
    -d '{"model_name": "gemma3-1b-FLM"}'

# 1. capture with the request wrapped inside: the SSE stream itself
#    is the sidecar (curl -N saves raw `data:` lines; stream_options
#    asks Lemonade for the usage chunk with authoritative counts).
#    NB: the JSON payload must stay on ONE line — a newline inside a
#    JSON string is invalid, so don't let your editor wrap it.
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

`gate.correlated.json` is a Chrome Trace with a `requests` track —
request spans as bars above the job bars. Open it at
<https://ui.perfetto.dev> (or `chrome://tracing`):

![xdna-trace correlated view in Perfetto](docs/images/perfetto-correlated-trace.png)

*(1B decode: 667 NPU jobs attributed to one request — request span,
per-hwctx job lanes, and userspace dispatch events in one view.)*

Requests whose span fell outside the trace window report `0 jobs` —
honest non-coverage, not fake attribution.

Notes:

- Wall-clock (journal) ↔ monotonic (trace) conversion uses the clock
  offset `record` embeds in the JSON. Old traces without the offset
  are refused, never guessed.
- **Span semantics:** lemond logs `POST ... - Streaming` when
  streaming *begins* — i.e. after prompt processing — so a request
  span covers **decode only**. Prefill jobs run before the span opens
  and are correctly *not* attributed to it; they still appear in
  `report`'s whole-window numbers. That's why `report` p50 (all jobs)
  and `correlate` p50 (decode jobs) can differ.
- lemond logs carry no request IDs; v1 synthesizes sequence numbers
  (`req-1`, `req-2`, ... in log order).
- `--sse` is repeatable; sidecars are assigned to requests in journal
  order.

### `probe` — capability check

Run as root (tracefs is root-only on most distros; without root the
error names the permission problem and suggests sudo):
prints available amdxdna tracepoints and their field schemas, and
errors loudly — never silently misparses — when the kernel's
tracepoints don't match the parser's expectations (tracepoint drift
between kernel releases).

## The evidence workflow (why this exists)

1. Something is wrong: a generation stalls, "server returned
   nothing", decode is slow today.
2. `sudo xdna-trace record -- <repro>` → `report` → you know job
   count, latency distribution, lane concurrency, IRQ rate.
3. `correlate` → you know which request, and its tok/s vs. its jobs.
4. Attach the JSON to the GitHub issue. Issues filed with a trace
   and per-job numbers are more likely to be triaged than "it's
   slow" reports.

## Overhead & benchmarks

`benchmarks/overhead.py` (needs the live host) runs paired
tracing-off/on decode measurements:

```bash
sudo .venv/bin/python benchmarks/overhead.py --runs 10 --threshold 5
```

Latest paired-bench result (Ryzen AI 7 350, gemma3-1b-FLM, warm):
**+0.38%** tok/s delta (positive = tracing faster), verdict PASS — details in
[benchmarks/RESULTS.md](benchmarks/RESULTS.md). Under a real mixed
workload (4k prompts, concurrent requests, batch embeddings) the
interleaved A/B delta was -0.36% — within noise. Both figures are
single-host indications (see Caveats below), not guarantees.

Backend comparison (one host, one model per workload class, planes
labeled): summarization/decode-bound → the NPU is 8.0× less energy
than CPU per task at the frozen boundary; the iGPU is a measured
honest negative (+56% package energy vs CPU). Embeddings/prefill-bound
→ the iGPU is 2.6× less energy than CPU and ~3× faster; the NPU is
cheapest but equivalence-flagged (cross-quant cosine gate FAIL).
Full matrix, caveats, and reproducibility ledger:
[benchmarks/RESULTS.md](benchmarks/RESULTS.md) — the pre-2026-12-12
"9.6×" headline is superseded there (cold-start outlier in its
median), not hidden.

## Privacy

Traces and reports contain identifiers from your machine: process
names and PIDs, hwctx instance IDs (which embed the submitting
process's PID), model names, and kernel version. Request content can
appear if you attach SSE sidecars (they carry prompts, chunk by
chunk). Nothing is sent anywhere by the tool itself — but if you
attach captures to a public issue, you are publishing that data.
Summarize with `report` (smaller, less identifying) rather than
attaching raw traces when possible.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e .[dev]
.venv/bin/pytest          # 173 tests collected, fully offline
```

The test suite runs against a fixture corpus (`tests/fixtures/`) —
captured `trace-cmd report` output with regression-anchored event
counts — so parser and report behavior are verifiable with no root,
no `/sys/kernel/tracing`, no `/dev/accel*`, and no NPU. That is also
what CI runs.

## Further reading

- [docs/ROUTING.md](docs/ROUTING.md) — the measured answer to
  "should this workload run on the NPU?" (routing table, verdict,
  caveats, copied from benchmarks/RESULTS.md).
- [docs/POSITIONING.md](docs/POSITIONING.md) — why this tool exists,
  the layer map, and the non-goals (read this before filing a
  "why no dashboard?" issue).
- [docs/ADAPTERS.md](docs/ADAPTERS.md) — the request-span contract a
  second runtime adapter must satisfy.
- [benchmarks/PROTOCOL.md](benchmarks/PROTOCOL.md) — the five-number
  benchmark protocol (TTFT, tok/s, inter-token p50, energy/token,
  decode power) and its frozen boundary rule.
- [benchmarks/RESULTS.md](benchmarks/RESULTS.md) — measured results
  (overhead, sensor spike, pass-1 matrix) with methodology and
  caveats.
- [SECURITY.md](SECURITY.md) — trust model, privilege drop, and
  known limitations. [CHANGELOG.md](CHANGELOG.md) — release history.

## License

MIT — see [LICENSE](LICENSE).
