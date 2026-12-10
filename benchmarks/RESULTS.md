# Overhead benchmark results

Latest run (v0.2.0 gate, M-A1 DoD item 5):

- date: 2026-12-05
- kernel: 7.3.6-arch1-2 (amdxdna 0.10.0), trace-cmd 3.4.0
- model: gemma3-1b-FLM via lemond 127.0.0.1:13305 (warm)
- N: 5 off + 5 on, 900 max_tokens, stream, paired alternating
- off: 37.33 ± 0.25 tok/s
- on:  37.19 ± 0.30 tok/s
- delta: +0.38% (threshold 5.0%)
- verdict: **PASS**

Warm decode ran ~37 tok/s (cold-load baseline was ~20 tok/s in
M1-BASELINE-20261204; runs here had the model resident and pinned by
prior activity).

Conclusion: amdxdna tracepoint tracing is effectively free at this
workload — well under the 5% [OPEN-B] threshold. "Production-safe
tracing" claim now rests on a measured number.

Re-run: `sudo .venv/bin/python benchmarks/overhead.py --runs 10`


## Interleaved paired A/B under a real mixed workload (2026-12-08)

Protocol: 3 rounds of alternated untraced/traced runs, p8k prompt +
128-token decode, sidecar wall-clock rates (trace-clock independent),
alternation defeats slow drift (thermal/cache), medians defeat
single-run noise. Same host as above (Ryzen AI 7 350, gemma3-1b-FLM
via lemond).

- untraced: 34.91 / 34.88 / 34.80 tok/s (median 34.88)
- traced:   35.04 / 34.90 / 35.01 tok/s (median 35.01)
- delta: -0.36% (traced marginally FASTER — i.e. noise)

Single-host indication, one machine, one model, n=3 per arm. Together
with the paired bench above: capture overhead is indistinguishable
from zero at these workloads.

## Causality a counter cannot give: FLM prefill chunking (2026-12-09)

A single `record` capture around streaming requests at four prompt
sizes (110 / 1176 / 4753 / 8213 tokens, gemma3-1b-FLM) showed prefill
TTFT stepping 0.58 → 1.25 → 4.18 → 7.12 s — and the trace explains
why: prefill executes in chunks of exactly **208 jobs with an
identical lane mix** (hwctx 14:156, 13:26, 12:26), regardless of how
full the chunk is. 4k and 8k prompts are exact integer multiples
(416, 624 jobs). An nvtop user sees "NPU busy" the whole time; only
the trace answers "why didn't my shorter prompt get faster" — chunk
quantization inside the FLM runtime, invisible to any counter
interface. (Held as internal evidence; not filed upstream — no
actionable surface in the wrapping repo.)

Repro: npu-campaign experiments/tier1/runs/20261209-f2-repro/.

## Sensor spike — gate 1(b/c): QUERY_SENSORS validates (2026-12-10)

Pre-stated criteria (npu-campaign/tasks/doctor/SPEC-draft.md); script:
benchmarks/sensor_spike.py. Idle 30 s → gemma3-1b-FLM decode
(256 tok, 36.2 tok/s) → idle 30 s, 2 Hz sampling via the doctor ioctl
probe; RAPL core-domain delta as the fabrication check (package-0
exposes no energy_uj on this machine).

| Phase | Median power | IQR |
|---|---|---|
| idle-1 | 273 mW | 273–274 mW |
| decode | **1980 mW** | sampled during active generation |
| idle-2 | 324 mW | 313–339 mW (warm decay tail) |

- P1 decode > idle, outside noise: **PASS** (7.2×; idle IQR ±1 mW)
- P2 return-to-idle within 20% of baseline: **PASS** (+18.7%, decay visible)
- P3 RAPL directional agreement: **PASS** (+1270 J core over the window)

Verdict: **PASS — power/clock overlay greenlit.** Clocks ride the same
ioctl (MP-NPU 1267 MHz / H 1810 MHz, constant across phases).
Derived first-cut energy figure: ~55 mJ/token at 36 tok/s (1.98 W ×
7.1 s / 256 tok) — single run, non-streaming, caveated; the benchmark
matrix (harness v2) is where this becomes a proper column.

Honest caveats: decode-phase sampling was incidental (client timeout
while server kept generating — the number is real mid-decode power but
the harness was accidental; the overlay's sampler replaces it).
Return-to-idle residual +19% suggests a thermal/utilization decay
worth measuring in harness v2. Column utilization stayed 0% peak —
plausible for a 1B model on this array, but the busy% overlay should
validate against a batched workload before being trusted.

## Overlay first live run (2026-12-10, v0.6.0 work @ 7577fec)

`record -o demo -- curl …gemma3-1b-FLM… 128 tok`: sidecar written with
18/18 samples over the 3.6 s window, zero errors; header carries the
final clock dict verbatim (drift 288.5 ms included). Power during
capture: 308 mW idle → median 1656 → max 1943 mW during decode —
consistent with the spike's 1980 mW.

Finding (expected behavior, now confirmed live): **per-job energy is
omitted at 250 ms sampling** — median job window is 7.25 ms, so
windows contain <2 samples and the integrator refuses (by design).
Request-level integration works (~10 samples/2.5 s span). Implication
for harness v2: job-level energy needs adaptive/denser sampling (or
request-level integration only, which is the figure that matters for
energy-per-token anyway). Recorded as a design constraint, not a bug.
