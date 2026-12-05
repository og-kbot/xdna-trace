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
