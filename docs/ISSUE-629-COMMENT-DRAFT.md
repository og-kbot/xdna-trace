# Draft comment for ROCm/FastFlowLM#629 — DO NOT POST without operator approval

*Status: draft 2026-12-20. Evidence labels follow #636 conventions.
Numbers: xdna-trace E4 (`benchmarks/RESULTS.md`, 2026-12-20).*

---

**Linux/Kraken trace evidence toward Hypothesis A vs B**

Environment: Ryzen AI 7 350 (Kraken Point, NPU 0x17F0), Arch Linux
kernel 7.3.9 (in-tree amdxdna), Lemonade + FLM serving
qwen3.5-4b-FLM and gemma3-1b-FLM. Profiling with xdna-trace
(github.com/og-kbot/xdna-trace, MIT), which
captures amdxdna tracepoints (job run/signaling fence, mailbox
set_tail/irq/rx_worker) and decomposes decode into per-token job
cycles [MY MEASUREMENT].

**Findings**

1. Decode issues ~3.35–3.40 jobs/token on both models
   [MY MEASUREMENT]. Within a token's cycle the cost is not
   uniform: qwen3.5-4b has one dominant job species (median
   57.1 ms, 53% of cycle); gemma3-1b has two heavy positions
   (~17–19 ms, ~40–43% each) [MY MEASUREMENT].
2. The firmware mailbox bracket (set_tail → irq → rx_worker,
   median 9.3 ms qwen = 12% of cycle; 7.2 ms gemma = 23%) is well
   below the dominant job and below any fixed-host-cost
   explanation of the deficit. 22–27% of brackets are ambiguous
   to pair on kernel ≥7.3.9 (id/opcode dropped from irq/rx print
   formats — temporal-nearest pairing used, ambiguity counted)
   [MY MEASUREMENT].
3. Dominant-job duration scales with model size (57.1 ms at 4B →
   ~18.6 ms at 1B), and whole-cycle effective bandwidth is
   similar for both models: text q4nx weights weighed on disk
   (qwen 2.75 GB, gemma 1.23 GB), streamed once per token over
   the measured cycle gives **25.6 GB/s (4B) and 28.4 GB/s (1B)**
   [ESTIMATE — assumes full weight stream per token, excludes
   KV/dequant traffic]. That shared ceiling is consistent with
   Hypothesis B; a fixed per-layer host cost (Hypothesis A)
   would not scale the dominant job this way [HYPOTHESIS].
4. Caveat: if only the dominant qwen job streams the weights,
   its rate is ~48 GB/s (official-class). Which job species
   streams weights is not established from tracepoints alone
   [NOT PROVEN]. Host here differs from the report (11 GiB RAM,
   DRAM speed unverified vs 2×32 GB DDR5-5600 at bus ceiling).

**Questions for maintainers**

1. Per decode token, which job(s) are expected to stream the
   full weight set, and is a second full stream expected
   anywhere (dequant staging)?
2. Is ~25–28 GB/s effective NPU-side read bandwidth on Linux
   consistent with known DMA-path configuration, or is there a
   setting (IOMMU, BO allocation pattern, power mode) that
   should roughly double it?
3. Would per-species weight-stream counters from FLM-internal
   builds help, or is the tracepoint decomposition sufficient?

Happy to share raw traces (Perfetto), run debug builds, or
bisect FLM/driver versions on this machine. The profiler is MIT
and its overhead was measured indistinguishable from zero on
this workload, so captures can be taken on production-like runs.
