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
