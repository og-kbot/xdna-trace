# Draft comment for ROCm/FastFlowLM#629 — DO NOT POST without operator approval

*v2 (2026-12-20): rewritten plain-language after operator review.
Hypotheses defined from #629; maintainer questions limited to what
we could not answer from public sources (#743, #636, open code).*

---

## Linux/Kraken token-level trace evidence for the A vs B question in #629

**Context from this issue:** on a Ryzen AI 7 350 (Kraken Point),
decode runs at ~50% of the official published benchmarks for the
same silicon, for both a dense 1B and a 35B MoE, while prefill is
near official speed. Two explanations fit, and the reporter notes
they cannot be distinguished from user space [1]:

- **Hypothesis A — fixed host-side cost per token:** each token
  pays a roughly constant orchestration/synchronisation cost
  (~1 ms per layer), which prefill amortises but decode pays
  repeatedly.
- **Hypothesis B — effective NPU memory bandwidth roughly halved:**
  back-computing from the 1B gives ~23 GB/s effective NPU read
  bandwidth vs ~47 GB/s implied by the official figures, even
  though host-visible DRAM bandwidth is at the bus ceiling.

**Our setup:** same SoC class (Ryzen AI 7 350, NPU 0x17F0), Arch
Linux kernel 7.3.9 with in-tree amdxdna, Lemonade serving
qwen3.5-4b-FLM and gemma3-1b-FLM. We profiled with xdna-trace
(https://github.com/og-kbot/xdna-trace, MIT), which records the
driver's per-job tracepoints — each job's start ("job run") and
completion ("signaling fence"), plus the mailbox messages between
host and firmware — then groups jobs into per-token cycles using
the correlated request stream. Note this avoids the hook-wrapper
contamination flagged in #636: tracepoints are kernel-side events,
and our tracing overhead measured indistinguishable from zero on
this workload [MY MEASUREMENT]. We also note `xrt-smi validate`
passes at ~51 TOPS GEMM on comparable systems [3], so synthetic
compute throughput is healthy; the deficit is in the LLM decode
path specifically, which is what per-token tracing can see and
aggregate utilisation counters (e.g. nvtop busy %) cannot.

**What we measured** [MY MEASUREMENT, single host, kernel 7.3.9]:

1. Decode issues ~3.35–3.40 jobs per token on both models. The
   jobs in a token are not equal: on qwen3.5-4b one job type takes
   a median 57 ms of the ~108 ms token cycle (53%); on gemma3-1b
   two job types take ~17–19 ms each. Unequal jobs are not by
   themselves a defect — they are the diagnostic: a fixed host
   cost (A) would not scale this way, a weight-streaming job (B)
   would.
2. The host↔firmware mailbox round trip (submit → IRQ → worker;
   median 9.3 ms qwen = 12% of cycle, 7.2 ms gemma = 23%) is a
   minority cost on both models, below what Hypothesis A needs
   to explain a 2× deficit.
3. The dominant job's duration scales with model size
   (57 ms at 4B → ~19 ms at 1B). With on-disk q4nx text weights
   weighed directly (qwen 2.75 GB, gemma 1.23 GB), streaming them
   once per token over the measured cycle gives 25.6 GB/s (4B)
   and 28.4 GB/s (1B) — the same effective bandwidth on both
   models [ESTIMATE]. Cross-model constancy is the signature
   Hypothesis B predicts; Hypothesis A predicts the opposite.

**What we cannot tell from tracepoints** [NOT PROVEN]: whether
all weights are read from DRAM once per token spread across the
token's jobs (→ ~26–28 GB/s, half of official), or whether the
one dominant job reads them all (→ ~48 GB/s for that job,
official-class, with the remaining cycle time spent elsewhere).
Estimates also exclude KV-cache traffic and any dequantisation
copies (unpacking 4-bit weights into 16-bit values). Our host
also differs from the report (11 GiB RAM, DRAM speed unverified).

**What we could not answer ourselves, after reading #636 and
#743:** PR #743's `decode.layer` hook (one dispatch per layer per
token, fused attention+MLP) and its Gemma4 result — moving
dequantisation onto the NPU cut staging from ~1.94 GiB to ~75 MiB
and improved prefill measurably [2] — suggest the stock path's
per-token job sequence is knowable from the design. Specifically:

1. For the stock (non-override) Linux decode path, what is the
   expected job sequence per token, and which job(s) stream the
   full weight set? Is there a second full read for
   dequantisation staging on qwen3.5/gemma3, as older paths had?
2. If weights are streamed once per token, is there a known
   Linux DMA/BO configuration (buffer allocation/chunking)
   expected to reach the official ~47 GB/s, beyond the factors
   already ruled out in this issue (IOMMU, power mode, context
   length, DRAM configuration)?
3. Minor driver point: kernel ≥7.3.9 dropped id/opcode from the
   mailbox IRQ/worker tracepoint formats, which makes firmware
   bracket pairing ambiguous (22–27% of our brackets). Restoring
   a sequence id there would make this class of measurement
   exact rather than probabilistic.

**Suggestions this evidence supports testing** (not conclusions):

- Use the #743 operator-override boundary to A/B stock vs
  dequant-on-NPU decode on Kraken/Linux, measuring per-token
  cycle decomposition — our tooling can supply the before/after
  job breakdown.
- If a single weight-streaming job is confirmed, profile the
  Linux DMA/BO path for that job specifically (buffer sizes,
  pinned vs pageable, chunking), since host-visible DRAM is
  already at ceiling.

Happy to share Perfetto traces, run debug builds, or bisect
FLM/driver/XRT versions on this machine.

**References**

[1] ROCm/FastFlowLM#629 — decode ~50% of official; Hypotheses A/B;
    ruled-out factors and environment.
    https://github.com/ROCm/FastFlowLM/issues/629
[2] ROCm/FastFlowLM#636 — performance roadmap, evidence labels,
    Q4NX/dequant measurements; and PR #743 (decode.layer hook,
    on-NPU dequant staging results).
    https://github.com/ROCm/FastFlowLM/issues/636
    https://github.com/ROCm/FastFlowLM/pull/743
[3] `xrt-smi validate` ~51 TOPS GEMM results reported in #636
    comments (device healthy at synthetic GEMM).
[4] xdna-trace measurements: benchmarks/RESULTS.md (E4 section,
    2026-12-20) in https://github.com/og-kbot/xdna-trace
