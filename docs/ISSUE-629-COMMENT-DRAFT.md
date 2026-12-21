# Draft comment for ROCm/FastFlowLM#629 — DO NOT POST without operator approval

*v3 (2026-12-20): source-spike informed. Version-pinned, hypotheses
defined, questions limited to what source alone cannot answer.*

---

## Linux/Kraken trace evidence on the Hypothesis A vs B question

**Context from this issue [1]:** decode at ~50% of official
benchmarks on Ryzen AI 7 350 (FLM v0.9.45, Ubuntu 26.04, kernel
7.0 DKMS), prefill near-par, host DRAM verified at bus ceiling.
Two candidate explanations, indistinguishable from user space per
the reporter:

- **Hypothesis A:** fixed per-token host-side cost (~1 ms/layer),
  amortised by prefill, paid every decode token.
- **Hypothesis B:** effective NPU-side DRAM bandwidth roughly
  halved (~23 GB/s back-computed vs ~47 GB/s official), specific
  to the NPU DMA path since host-visible bandwidth is at ceiling.

**Our environment** [MY MEASUREMENT]: Ryzen AI 7 350 (0x17F0),
Arch Linux kernel 7.3.9 in-tree amdxdna, Lemonade serving
FLM v1.0.15 / XRT 2.25.00, qwen3.5-4b-FLM and gemma3-1b-FLM,
11 GiB RAM (speed unverified — differs from reporter's host).
Profiling: xdna-trace (MIT, github.com/og-kbot/xdna-trace)
records amdxdna job + mailbox tracepoints and correlates them to
requests; per-token token counts here are SSE chunk counts
(one chunk per token on FLM — lemond's journal carries no token
counts in this build). Tracing overhead measured
indistinguishable from zero (paired A/B, ≤0.4%).

**Decode structure (source, FastFlowLM main):** both engines
decode as embedding → one fused all-layers `layers_run`
submission → lm_head (`gemma_text_npu.cpp:forward()`,
`qwen3_5vl_npu.cpp:forward()`; qwen lm_head shares the layer
context via `qwen3_5_decode.switches`). There is **no per-token
dequantisation staging in decode**: gemma's separate dequant
kernels run only in prefill (once per layer per chunk into bf16
buffers); qwen prefill fuses dequant into its matmul kernels.
Decode layer kernels receive packed weights directly. So the
"second full read for dequant staging" variant of B does not
apply to stock decode on current source [SOURCE, main branch;
installed v1.0.15 binaries assumed equivalent — please correct
if the release differs].

**Measurements** [MY MEASUREMENT]:

1. ~3.35–3.40 jobs/token decode on both models — consistent in
   count with the ~3 host submissions (embed, layers_run,
   lm_head); exact runlist→fence-job mapping is driver-internal
   and we do not claim it.
2. Per-token cost is concentrated: qwen dominant job median
   57.1 ms (53% of summed position medians); gemma two heavy
   positions ~17–19 ms. Dominant duration scales with model
   size (57 → ~19 ms, 4B → 1B).
3. Host↔firmware mailbox bracket is a minority cost under
   temporal-nearest pairing (median 9.3 ms qwen, 7.2 ms gemma),
   but pairing is ambiguous on kernel ≥7.3.9 (id/opcode dropped
   from IRQ/worker formats; 22–27% ambiguous) and the bracket
   value is pairing-sensitive — we do not rest conclusions on
   its precise value.
4. Effective bandwidth, text `model.q4nx` bytes streamed once
   per token (weighed on disk: qwen 2,750,560,152 B; gemma
   1,229,131,768 B) over measured per-request decode span:
   **~36 GB/s (qwen), ~40 GB/s (gemma)** [ESTIMATE — excludes
   KV traffic; assumes one full weight stream per token]. Both
   models land in the same range, below the ~47 GB/s official
   figure but above the ~23 GB/s back-computed in this issue;
   host memory differs, so treat as directional.

**Reading:** size-scaling dominant job + minority mailbox cost +
similar effective bandwidth across a 4× size range is the
pattern Hypothesis B predicts and Hypothesis A does not.
Remaining gap to official figures on this host may be memory
configuration (ours unverified) rather than runtime structure.

**Questions only a maintainer can answer:**

1. Is the runlist→job mapping above (embed / layers_run /
   lm_head ≈ our ~3 jobs/token) correct, and does the layer
   kernel stream packed weights in-kernel as the source implies?
2. On Linux/Kraken at bus-ceiling DRAM, is ~36–40 GB/s effective
   within expected range, or is there a DMA/BO configuration
   (allocation/chunking) expected to reach ~47 GB/s beyond the
   factors already ruled out here?
3. (Driver, for awareness) kernel ≥7.3.9 mailbox tracepoints
   dropped id/opcode, forcing probabilistic pairing in external
   profilers. A sequence field would make this measurement exact.

**Offer:** raw Perfetto traces and correlated JSONs available;
happy to run debug builds or bisect FLM/XRT versions on this
machine, and to A/B stock vs #743-style on-NPU dequant decode
with before/after per-token breakdowns if useful.

**References**

[1] ROCm/FastFlowLM#629 — deficit, Hypotheses A/B, ruled-out
    factors. https://github.com/ROCm/FastFlowLM/issues/629
[2] ROCm/FastFlowLM#636 — roadmap/evidence conventions; PR #743 —
    decode.layer hook, dequant staging results.
    https://github.com/ROCm/FastFlowLM/issues/636
    https://github.com/ROCm/FastFlowLM/pull/743
[3] xdna-trace E4 measurements: benchmarks/RESULTs.md (E4 section,
    2026-12-20), https://github.com/og-kbot/xdna-trace
