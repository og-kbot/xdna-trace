 Must-read first:

 1. Architecture-aware analytical models for AIE — ICPP '25, via dl.acm.org. The paper
 gives you the XDNA→XDNA2 parameter delta in one table (compute tiles 16→32, memory tiles
 4→8, accumulator registers 36→40, channel bandwidth 4→8 B/cycle) and builds roofline-style
 models predicting kernel performance from memory structure and latency. Their GEMM kernels
 hit 95% of compute peak with data in local memory, >90% streaming from main memory. This
 is the theoretical frame your per-job latency and lane-utilization numbers from xdna-trace
 should be interpreted against. [1]

 2. GEMM optimization across Ryzen AI generations — systematic methodology paper covering
 both XDNA and XDNA2, using IRON. Two things relevant to your tool: they exploit the NPU's
 hardware trace unit for cycle-accurate profiling (worth knowing as a possible future
 capture lane alongside tracefs), and they document the command-processor-driven data
 movement model — ShimTile DMAs, MemTile L2 staging — that explains the job shapes
 xdna-trace records. [2]

 3. The programming-model comparison — a FlashAttention case study across IRON
 (close-to-metal, MLIR-AIE underneath), DATO (task-graph), and MLIR-AIR (loop-nest). If
 you're ever deciding how applications should target this NPU, this is the trade-off map:
 explicit tile/DMA control vs compiler-managed placement. Companion: the IRON paper itself,
 and the live MLIR-AIE compilation-stages doc (CompilableDesign → xclbin → NPUKernel → XRT
 hw_context — the exact layering your driver tracepoints sit beneath). [3][4][5]

 4. The driver substrate xdna-trace actually traces — kernel.org's accel/amdxdna
 documentation (mailboxes, mixed spatial/temporal scheduling, process isolation), plus
 aie2_ctx.c in torvalds/linux, where trace_xdna_job() fires in aie2_sched_notify —
 literally the tracepoint your tool consumes, with sequence numbers and completion fencing.
 The amd/xdna-driver UAPI header defines the hwctx creation, doorbell, and firmware
 debug/trace buffer types underneath it. Reading these three together is the fastest way to
 know what your trace data can and cannot prove. [6][7][8]

 Benchmarking methodology worth stealing

 The AIEHalide paper (PACT '26) is exemplary on protocol: peaks computed explicitly (cores
 × MACs/cycle × clock × 2), 5 warmup + 10 timed iterations, tile-subset disclosure when a
 shim tile is unavailable (they ran 16 of the XDNA 4×5 array's 20 cores —
a 4×4 subset — and said so; erratum 2026-12-27: this note previously
said "16 of 32", conflating XDNA2's grid), and headroom stated as "%
 of peak." A SC26 poster on VLIW scheduling makes the complementary point from the other
 direction: a hand-scheduled kernel sustaining 1,777 of 1,843 GFLOPS on a single tile, but
 only 21.4 TFLOPS array-wide when data streams from DRAM — i.e., peak numbers without the
 memory story are marketing. If xdna-trace ever reports utilization percentages, adopting
 this disclosure discipline (state the peak assumption, warmups, tile subset) is what
 separates a measurement from a number. [9][10]

 Application-layer reading

 - STEEL — sparsity-aware fused attention on XDNA, compiled via LLVM-AIE, run under
   XRT/PyXRT. Useful as "what a real workload's job graph looks like." [11]
 - GAMA — GEMM on Versal AIE2 (not Ryzen): the techniques transfer (buffer placement,
   staggered kernel placement, congestion avoidance), the absolute numbers (165 TOPS int8)
   do not — different array/clocking. Read for method, not targets. [12]
 - MLIR-AIR — a fused multi-head attention in ~150 lines via loop-nest-to-spatial mapping;
   the cleanest statement of the compiler-driven alternative to hand-placed IRON designs.
   [13]
 - CIDR '26 workshop paper ("Does A Fish Need a Bicycle?") — argues the DBMS case for
   on-chip NPUs and notes the XDNA2 grid configuration isn't fully public, which is itself
   useful calibration for how much of this architecture you must reverse-engineer from
   manuals and trace data rather than read. [14]

 The architect's synthesis for your stack

 The layering is now clear end-to-end: application (IRON/MLIR-AIE or XRT) →
 hw_context/doorbell → amdxdna driver → firmware mailbox/IPC → tiles. xdna-trace lives at
 the driver layer, correlating trace_xdna_job events upward to Lemonade requests. The
 papers suggest two concrete evolutions worth considering someday: (1) publish your
 peak/warmup/tile-subset assumptions in every report, per the PACT/SC26 discipline; (2)
 investigate the hardware NPU trace unit (used by the GEMM paper for cycle-accurate
 measurement) as a second capture lane under the tracefs one.

 References

 [1] Architecture-Aware Models of AI Engines (ICPP '25) —
 https://dl.acm.org/doi/full/10.1145/3754598.3754612

 [2] Striking the Balance: GEMM Across Ryzen AI Generations —
 https://arxiv.org/abs/2512.13282

 [3] Programming AMD XDNA NPUs: FlashAttention case study —
 https://arxiv.org/abs/2609.21264

 [4] IRON: close-to-metal NPU programming interface — https://arxiv.org/abs/2504.18430

 [5] MLIR-AIE compilation stages —
 https://xilinx.github.io/mlir-aie/dev/programming_guide/compilation_stages/

 [6] Linux kernel accel/amdxdna documentation —
 https://kernel.org/doc/html/latest/accel/amdxdna/index.html

 [7] torvalds/linux aie2_ctx.c (trace_xdna_job) —
 https://github.com/torvalds/linux/blob/master/drivers/accel/amdxdna/aie2_ctx.c

 [8] amd/xdna-driver UAPI header —
 https://github.com/amd/xdna-driver/blob/main/src/include/uapi/drm_local/amdxdna_accel.h

 [9] AIEHalide (PACT '26) — https://pact2026.github.io/program/papers/pact26-final56.pdf

 [10] VLIW Scheduling poster (SC26) —
 https://sc26.supercomputing.org/proceedings/posters/poster_files/rpost313s2-file3.pdf

 [11] STEEL: sparsity-aware fused attention on XDNA — https://arxiv.org/abs/2607.09385

 [12] GAMA: GEMM on Versal AIE2 — https://arxiv.org/html/2504.09688v2

 [13] MLIR-AIR: loop nests to silicon — https://arxiv.org/abs/2510.14871

 [14] On-chip NPUs in DBMS (CIDR '26) —
 https://www.vldb.org/cidrdb/papers/2026/p24-baumstark.pdf
