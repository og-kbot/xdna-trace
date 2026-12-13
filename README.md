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
- Root required for `record` / `probe` / `recover` (tracefs is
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
output is good for bug reports. Sensors and Lemonade are warn-level;
everything else failing means capture cannot work here.

### `probe`: capability check

Run as root (tracefs is root-only on most distros; without root the
error names the permission problem and suggests sudo). Prints
available amdxdna tracepoints and their field schemas, and errors
loudly when the kernel's tracepoints do not match the parser's
expectations (tracepoint drift between kernel releases, including
field-level drift).

### `record`: capture

`record` enables the amdxdna tracepoints, runs your workload (or
waits `--duration` seconds), and writes `PREFIX.dat` (raw) plus
`PREFIX.json` (Chrome Trace, opens in ui.perfetto.dev). Default
`PREFIX` is `./xdna-trace-<timestamp>`.

**Power and energy (v0.6+):** `record` samples NPU power and clocks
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

### `report`: summarize

```bash
xdna-trace report mytrace.json          # newest ./xdna-trace-*.json if no arg
xdna-trace report mytrace.json --json   # same numbers, one JSON object
```

Example (real output, 1B model decode on a Ryzen AI 7 350).
Aggregate busy is the sum of job durations over the trace window and
can legitimately exceed 100% when hardware contexts overlap; the
per-lane lines below it are each capped at 100%:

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

- Aggregate busy may exceed 100%: it sums job durations over the
  window; jobs genuinely overlap across hardware contexts. The
  per-lane lines (interval-union per hwctx, each <=100%) are the
  per-context utilization; their sum is the real device utilization
  ceiling.
- Latency is per-job (one decode token is several jobs),
  nearest-rank percentiles.
- Mailbox IRQ ~1.00/job is the firmware-IPC round trip per job.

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

Requests whose span fell outside the trace window report `0 jobs`. This is
non-coverage and not fabricated attribution.

- Wall-clock (journal) to monotonic (trace) conversion uses the clock
  offset `record` embeds in the JSON. Old traces without the offset
  are refused, never guessed.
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
honest negative (+56% package energy vs CPU). Embeddings/prefill-bound,
the iGPU is 2.6x less energy than CPU and ~3x faster; the NPU is
cheapest but equivalence-flagged (cross-quant cosine gate FAIL).
Full matrix, caveats, and reproducibility ledger:
[benchmarks/RESULTS.md](benchmarks/RESULTS.md) and
[docs/ROUTING.md](docs/ROUTING.md). The pre-2026-12-12 "9.6x"
headline is superseded there (cold-start outlier in its median),
not hidden.

**Scope of all numbers in this repo:** one host (Ryzen AI 7 350),
one model per workload class, three trials per cell, and the NPU
plane is not like-for-like with the CPU/iGPU plane. See
[docs/ROUTING.md](docs/ROUTING.md) for the full statement.

## Privacy

Traces and reports contain identifiers from your machine: process
names and PIDs, hwctx instance IDs (which embed the submitting
process's PID), model names, and kernel version. Request content can
appear if you attach SSE sidecars (they carry prompts, chunk by
chunk). Nothing is sent anywhere by the tool itself, but if you
attach captures to a public issue, you are publishing that data.
Summarize with `report` (smaller, less identifying) rather than
attaching raw traces when possible.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e .[dev]
.venv/bin/pytest          # 177 tests collected, fully offline
```

The test suite runs against a fixture corpus (`tests/fixtures/`):
captured `trace-cmd report` output with regression-anchored event
counts, so parser and report behavior are verifiable with no root,
no `/sys/kernel/tracing`, no `/dev/accel*`, and no NPU. That is also
what CI runs.

## Pointers

- [docs/ROUTING.md](docs/ROUTING.md): the measured answer to
  "should this workload run on the NPU?"
- [docs/POSITIONING.md](docs/POSITIONING.md): deeper background.
  Why the tool exists, the layer map, non-goals, adjacent tools,
  and the adapter contract for a second runtime.
- [benchmarks/README.md](benchmarks/README.md): the measurement
  harness, script by script.
- [benchmarks/RESULTS.md](benchmarks/RESULTS.md): measured results
  with methodology and caveats.
- [SECURITY.md](SECURITY.md): trust model, privilege drop, known
  limitations. [CHANGELOG.md](CHANGELOG.md): release history.

## License

MIT. See [LICENSE](LICENSE).
