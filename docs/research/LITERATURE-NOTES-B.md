# Literature notes — pass B (independent blind extraction)

## Preamble: method, fetch log, blinding

- Date of extraction: 2026-12-27 (host clock at fetch time).
- Method: every source fetched from its public URL with `curl -sL` into
  `/tmp/harvest-b/`; HTML tag-stripped to text with a python3 one-liner,
  PDFs converted with `pdftotext -layout`. No source was read via a
  search-result snippet alone; every claim below traces to a section,
  table, figure, or `file:function`/line in the fetched copy.
- Blinding: per brief, I did **not** read `docs/LITERATURE-NOTES.md`,
  `docs/BACKLOG.md`, or any existing summary of these papers. The only
  repo doc read was `README.md` (tool context: userspace profiler over
  amdxdna tracepoints on Ryzen AI 7 350 / XDNA2; standing question =
  where time goes inside the NPU — memory/DMA vs compute vs firmware —
  and what userspace can measure vs only model). Nothing else in the
  repo was opened.
- Fetch results: 13/14 on first URL. **A2** (ACM DOI
  10.1145/3754598.3754612) returned a Cloudflare 403 challenge page;
  fetched instead the OSTI author copy
  (`osti.gov/servlets/purl/3377165`, 9-page PDF), which carries the
  same ICPP '25 reference format. **A4** read as the rendered
  kernel.org HTML rather than raw rst (same content; cited by
  section heading). **B2** arXiv HTML route not attempted beyond the
  brief's note; PDF of arXiv:2504.18430 read. **B4** SC26 poster PDF
  is a single-page poster — text extraction is layout-scrambled;
  numbers cross-checked against its abstract column.
- Caveat: several arXiv IDs in this set postdate ordinary indexing
  (B1 arXiv:2609.*, B5 arXiv:2607.*); they are reported as fetched,
  versioned `v1`, and treated as preprints, not peer-reviewed facts.

---

## A1. AIEHalide: Compiling Halide to Spatial NPU Dataflow with Constrained Autoscheduling — PACT '26 (final56.pdf, Oct 2026)

**Claims:** First compiler mapping Halide programs onto spatial
dataflow NPUs (XDNA/XDNA2). Halide pipeline stages → compute tiles,
producer–consumer edges → streaming channels, fusion → tile-local
storage; DMA descriptors, buffer depths and host sequences derived
automatically; lowering via mlir-aie/IRON. A "feasibility-first"
constrained autoscheduler searches tile geometry, core mapping,
buffer depths and layouts under hard L1/L2 capacity constraints —
hard pruning instead of Halide-style beam search or TVM-style
measured trials (Abstract; §1, §3–§4). Same Halide source ports
XDNA → XDNA2 with zero source changes (§1, §5).

**Facts:**
- Tile: VLIW core + 64 KB L1 scratchpad + DMA engine; MemTile =
  512 KB shared L2 per column; shim tiles bridge to DDR (L3)
  (Abstract; §1, Fig. 1). No hardware caches — all movement is
  software-managed DMA descriptors/streaming (§1).
- XDNA (AIE2): 4×5 = 20 compute tiles at 1.25 GHz, ~10 TOPS int8
  peak. XDNA2 (AIE2P): 4×8 = 32 tiles, datapath widened to 512
  int8 MACs/cycle, ~50 TOPS int8 (§1; Table 2 hardware params).
- Cost model is a max-of-levels roofline plus overhead (§4, Eq. 3):
  `T = max(Tcompute, TL2→L1, TDRAM, Tshim) + Toverhead`; overhead =
  per-tile-iteration (~3 µs/tile on XDNA2, "calibrated against
  hardware") + DMA setup (§4). This is a *model* the compiler
  trusts for pruning — not a runtime measurement.
- Microkernel shapes per dtype (Table 4); GEMM contractions and
  some cases still need external hand kernels for peak (§3.4/3.6).
- Exceeding L1 (64 KB) or L2 (512 KB/col) *prevents compilation* —
  hard failure, not slowdown (§1). A 4×4 GEMM in raw IRON takes
  ~250 lines of infrastructure (§1).

**Numbers, with conditions:**
- int8 GEMM 5.42 TOPS = 53% of peak on XDNA; 25.46 TOPS = 62% of
  peak on XDNA2; int16 6.18 TOPS = 60% on XDNA2 — same source,
  autoscheduler-chosen asymmetric tiles/layouts per platform
  (Abstract; §1; §5). Peaks are the 10/50 TOPS figures above.
- Autoscheduler example (§4): tile-4096 config predicted slower on
  XDNA2 than tile-512 (103 µs) due to ~3 µs/tile overhead — the
  overhead term, not compute, flips the choice.
- Evaluation workloads incl. blur→sharpen pipeline, GEMM, softmax
  (described as DMA-bound, three-pass fused max/exp/normalize),
  LLaMA-2 attention (§3.6 Table 3, §5); end-to-end latency table
  reports 5 runs after 2 warmups (§5, Table 5 area).

**Gaps:** Compiler-side only. Nothing about the Linux driver,
tracepoints, job/fence lifecycle, firmware (ERT/MERT), clocks at
runtime, or DMA-vs-compute split *as observable from userspace*.
The ~3 µs/tile overhead is calibrated, not decomposed (firmware?
DMA setup? host?). Latencies are end-to-end per kernel, not
per-phase inside a job.

**Candidates:**
- Roofline-max check as a profiler feature: given a captured job's
  dtype/shape (if recoverable) and measured duration, classify
  compute- vs DRAM- vs L2-bound via Eq. 3 levels — use case:
  "this decode job is DRAM-bound; no kernel change fixes it."
- Per-tile-iteration overhead audit: compare measured per-job
  fixed cost (intercept of duration vs tile count across shapes)
  against the ~3 µs/tile model — use case: detect firmware/setup
  regressions the compiler model cannot see.

---

## A2. Architecture-Aware Models of AI Engines for High-Performance Matrix Matrix Multiplication — ICPP '25 (ACM 10.1145/3754598.3754612; OSTI author copy read)

**Claims:** Extends CPU analytical GEMM models to AIE-ML by adding
memory-structure/throughput/latency terms (local-memory access
cost, DMA channel limits, main-memory bandwidth sharing); the
models *prescribe* register-tile sizes and array blocking
(SUMMA-style) rather than merely describing them (Abstract; §1, §3).

**Facts:**
- Hardware parameters tabled per generation (Table 1): XDNA 16
  compute tiles in their probed configuration vs XDNA2 32 (note:
  16, not 20 — their XDNA configuration excludes some tiles;
  flagged, not resolved), memory tiles 4→8, interface tiles 4→8,
  channel bandwidth 4→8 B/cycle (§2.1, Table 1).
- MMAC instruction shapes/latencies and register requirements per
  dtype (Table 2): e.g. int8 XDNA2 8×8×8, int16 4×4×8,
  bf16/bfp16 8×8×8 with latency 3 where others are 2.
- Key modeling correction (§3.2.1, §5): a register tile big enough
  to saturate MMAC may be too small to hide local-memory load
  cost; both A and B operands can need two loads when a register
  dimension = 1 (int8 XDNA1 at mr=1; bf16 when mr or nr = 1),
  halving achievable peak — "bandwidth-sensitive sizes."
- Interface tiles share main-memory bandwidth; aggregate demand
  of Ptiles streams exceeds DRAM bandwidth, so ≥2 streams and
  broadcast/scatter via MemTiles are structural, not optional
  (§2.2–2.3). XDNA2 replaces bf16 with block-FP; authors note no
  public documentation on its use at time of writing (§2.1.1).
- Toolchain for measurements: Ryzen AI Software v1.3.1, XRT
  v2.19, MLIR-AIE; kernel cycle counts from the kernel itself
  (§5) — i.e. in-simulator/on-tile counters, not OS-visible.

**Numbers, with conditions:**
- Up to **95% of compute peak** with operands resident in local
  memory; **>90% of peak** with operands in main memory —
  low-precision (int8/int16/bf16) GEMM kernels, single-kernel
  scope (Abstract; §5). Conditions matter: resident-vs-streaming
  is exactly the 95-vs-90 split.
- Small-K regime collapses: at K=64, "up to 24% of compute peak
  for int8 and 25% for bfloat16" (XDNA1), attributed to output
  store throughput / insufficient amortization (§5.3). A
  bandwidth-derived ceiling of 50% of peak is computed for a
  size-64 case.
- Stationary-B vs stationary-C trade-off quantified in §5.3.2
  (conditions: dtype, mr/nr choices); figures plot achieved vs
  modeled throughput per dtype/generation (§5, Figs.).

**Gaps:** Analytical + microbenchmark cycles only. No driver,
no job submission path, no firmware, no clocks/power, no
concurrency. The model predicts kernel-internal time; it says
nothing about the host↔device transfer that precedes a job or
the mailbox round-trip that closes it. Their 16-tile XDNA1
config vs the commonly cited 20 is unexplained in the text I read.

**Candidates:**
- Model-vs-measured residual report: plug captured per-job
  durations into this paper's tile-cost inequalities to flag
  jobs whose duration exceeds the memory-bound floor (candidate
  firmware/scheduling overhead) — use case: triage "slow decode"
  traces into model-explained vs unexplained time.
- "Bandwidth-sensitive size" detector: shapes where mr/nr = 1
  predict ~50% ceiling — use case: warn when a workload's GEMM
  shapes sit in a known bad corner.

---

## A3. Striking the Balance: GEMM Performance Optimization Across Generations of Ryzen™ AI NPUs — arXiv:2512.13282v1 (15 Dec 2025)

**Claims:** One systematic methodology (analytical modeling +
multi-level tiling + on-the-fly tensor transforms in DMA
descriptors) optimizes GEMM on both XDNA and XDNA2; end-to-end
throughputs claimed state-of-the-art for Ryzen AI NPUs
(Abstract; §1).

**Facts:**
- Architecture (§3.1, Fig. 1): CompTiles with L1, single row of
  MemTiles (L2) below the array, ShimTiles row to DRAM; DMAs on
  all tiles; a runtime processor ("controls data movement
  between ShimTiles and DRAM at runtime" — the firmware role,
  §3.1) — named here as architecture, not measured.
- DMA channels (§3.2): Comp/Shim tiles 2× MM2S + 2× S2MM;
  MemTiles 6+6. Comp/Shim DMAs do 3D addressing, MemTiles 4D —
  exploited so tensors stay in plain row/column-major layout in
  DRAM with **no explicit pre-tiling** (§3.2, §4.3). Output-
  stationary mapping: C tiles stay in L1 during K-reduction,
  then drain via MemTile to DRAM (§4.2.1–4.2.2).
- Double-buffering on L1 *and* L2 for inputs A/B; single-buffer
  output C per core (§4.2). Single-core-optimal kernel sizes do
  **not** compose: at array level a memory-bound kernel gives
  only 17.86 TOPS int8-int16 on XDNA2 vs 48.36 TOPS array peak
  at max clocks — array-optimal kernels use lower k_ct, higher
  m_ct/n_ct, trading per-core MACs/cycle (192.0 vs 217.6) for
  balance (§5.2, §5.3).
- BD (buffer descriptor) reconfiguration cost "between NPU &
  DRAM" treated as a first-order term (§5.3.3); §5.3.2 covers
  the single-output-buffer choice.

**Numbers, with conditions:**
- End-to-end up to **6.76 TOPS int8 / 3.14 TOPS bf16 (XDNA)** and
  **38.05 TOPS int8 / 14.71 TOPS bf16 (XDNA2)** (Abstract; §1, §5).
  Conditions: Minisforum UM790 Pro (Ryzen 9 7940HS, Phoenix/XDNA)
  and ASRock 4×4 Box (Ryzen AI 7 350, Krackan/XDNA2) — i.e. the
  same SoC class as xdna-trace's host; dual-channel DDR5-5600;
  NPU forced to **turbo/max performance via driver commands**
  (§5). "Up to" = best over shapes/sweeps.
- Peak assumptions: 1.0 GHz XDNA, 1.8 GHz XDNA2, read back via
  XDNA driver commands; XDNA2 array peak 48.36 TOPS at that
  clock (§5.2). Note A1 cites ~50 TOPS — consistent within
  rounding/clock choice.
- Single-core results measured "via hardware tracing" incl.
  bank-conflict stalls; L1 usage 94–97% in top solutions
  (Tables 1–3, §5.1). Tables 2–3 give specific kernel sizes,
  e.g. XDNA int8-int16 64×216×64 → 217.6 MACs/cycle/core.

**Gaps:** GEMM-only; IRON-compiled static dataflow; no driver/
firmware/job-lifecycle content; no runtime clock/power telemetry
beyond "turbo mode on"; no multi-workload concurrency. The
"hardware tracing" used for Table 1 is not identified (likely
compile-time/simulator or kernel counters) — **hypothesis-only**
link to OS tracepoints, not stated in paper.

**Candidates:**
- Turbo/clock disclosure in traces: A3 had to *force* max clock
  via driver commands for reproducible numbers — candidate:
  record/query clock+power-mode per capture (already the
  power-sidecar idea) and flag non-turbo captures in `report`.
  Use case: two captures of the same workload differing 1.8× —
  clock, not code.
- Shape-aware roofline floor per job (see A2 candidate) using
  A3's balanced-kernel parameters as the achievable reference.

---

## A4. Linux kernel documentation: accel/amdxdna (amdnpu.rst, rendered HTML, kernel.org latest)

**Claims:** Authoritative architecture/driver overview for the
in-tree amdxdna driver: device model, firmware split, mailboxes,
scheduling, use flow, error handling, telemetry (§§ "Micro-
controller", "Mailboxes", "Resource Solver", "High-level Use
Flow", "Error Handling", "Telemetry").

**Facts:**
- Firmware on a microcontroller: **ERT** (isolated non-privileged
  context per workload context; also executes user ctrlcode) and
  **MERT** (single privileged context servicing management
  commands). Privileged channel bound to one mailbox; one user
  channel + mailbox per workload context ("Mailboxes").
- L2 (MemTile row): Phoenix/Hawk Point 2560 KB total; Strix
  Point 4096 KB. DMA engines move host DDR ↔ MemTiles ("Shared
  L2 Memory"). — Cross-check: A1 states 512 KB *per column*;
  8 columns × 512 KB = 4096 KB for Strix-class; consistent.
- Spatial partitions by column groups, PASID-isolated, set up
  dynamically; mixed spatial+temporal sharing with PASID
  re-binding ("Process Isolation Hardware", "Mixed Spatial and
  Temporal Scheduling"). Concurrency caps: Phoenix/Hawk Point
  6 concurrent workload contexts; Strix Point 16 ("…Scheduling").
- **Resource Solver** (in-driver) allocates columns using
  workload metadata (columns required) + hints + heuristics;
  firmware enforces its binding decisions ("Resource Solver").
- Workload = two compiler binaries: array **overlay** (stream-
  switch config + compute-tile ELF) and **ctrlcode** (XAie_
  TxnOpcode sequence orchestrating it) ("Application Binaries").
- Per-context 64 MB host-resident instruction buffer, PASID-
  protected, mapped into both ERT and userspace; ctrlcode copied
  there ("Per-context Instruction Buffer"). Global privileged
  buffer for MERT error records ("Global Privileged Buffer").
- DMA host↔L2 is effected by `XAIE_IO_BLOCKWRITE` opcodes in
  ctrlcode executed by ERT ("DMA Operation") — i.e. DMA issue is
  firmware-paced, inside the job, not a host syscall per transfer.
- Completion: ERT end-of-ctrlcode raises MSI-X; driver wakes the
  waiting workload ("High-level Use Flow"). Each ERT has its own
  MSI-X vector; MERT one shared ("PCIe EP").
- Error path: MERT pauses the faulting context, async message on
  privileged channel; driver supplies a buffer, MERT captures
  partition registers, driver decodes ("Error Handling").
- Telemetry via MERT: L1 interrupt counter, DMA counter, deep-
  sleep counter, "etc." ("Telemetry") — named but not enumerated
  or exposed as an ABI here.
- Userspace stack named: Peano (LLVM-based single-core compiler),
  IRON (array compiler over Peano), XRT runtime + xdna-driver
  shim ("Userspace components").

**Numbers, with conditions:** L2 totals and context caps above
(per-SoC conditions stated). No clocks, bandwidths, or latencies
given anywhere in this doc — every such number below comes from
the papers, not the kernel docs.

**Gaps:** No tracepoint documentation at all (the driver exposes
events — see A5 — but this doc never mentions them). No job/
fence/seq semantics, no QoS/preemption policy details, no
telemetry ABI, no statement of how long mailbox round-trips or
context setup take. "Resource Solver heuristics" are undescribed.

**Candidates:**
- Doc-gap candidate for the tool: since kernel docs omit
  tracepoints entirely, a `doctor` hint ("enable amdxdna
  tracepoints; not documented upstream") is genuinely load-bearing
  for new users. Knowledge-level, captured here.

---

## A5. torvalds/linux: drivers/accel/amdxdna/aie2_ctx.c + include/trace/events/amdxdna.h (master, fetched 2026-12-27)

**Claims:** n/a (driver source). This is the ground truth for
what userspace tracing can see.

**Facts — tracepoint inventory (amdxdna.h, complete):**

| Event | Class fields | Print |
|---|---|---|
| `amdxdna_debug_point` | `name` (string), `number` (u64), `str` (string) | `"%s:%llu %s"` |
| `xdna_job` | `name`, `str` (strings), `fence_context` (u64), `fence_seqno` (u64), `seq` (u64), `op` (u32) | `"fence=(context:…, seqno:…), %s seq#:… %s, op=%u"` |
| `mbox_set_tail` (via `xdna_mbox_msg`) | `name`, `chann_id` (u32), `opcode` (u32), `msg_id` (u32) | `"%s.%d id 0x%x opcode 0x%x"` |
| `mbox_set_head` (via `xdna_mbox_msg`) | same | same |
| `mbox_irq_handle` (via `xdna_mbox_name_id`) | `name`, `irq` (int) | `"%s.%d"` |
| `mbox_rx_worker` (via `xdna_mbox_name_id`) | same | same |

**Facts — emission sites located in aie2_ctx.c (the only file in
scope):** `xdna_job` is emitted exactly four times, all with
`name = hwctx->name` and `op = drv_cmd ? drv_cmd->opcode :
DEFAULT_IO` (except job-free, always `DEFAULT_IO`):
1. `aie2_sched_notify()` (~L232) — `"signaling fence"`, emitted
   **before** `dma_fence_signal(fence)`; also bumps `completed++`
   and ups `job_sem`. This is the firmware-response handler path.
2. `aie2_sched_job_run()` (~L404) — `"job run"`, first thing in
   the DRM scheduler callback; precedes mailbox-channel check.
3. `aie2_sched_job_run()` (~L468) — `"sent to device"`, emitted
   on the `out:` path **unconditionally** — including when the
   submit returned an error and the fence was already put
   (the `if (ret)` branch falls through to it). A parser must
   not treat "sent to device" as proof of device acceptance.
4. `aie2_sched_job_free()` (~L480) — `"job free"`, in the DRM
   scheduler's free callback; note `job->drv_cmd` "could be freed"
   so op is forced to `DEFAULT_IO` here — internal-command jobs
   are indistinguishable at free time.

Other aie2_ctx.c mechanics relevant to timing interpretation:
- Submit branches (`aie2_sched_job_run`): driver-internal cmds
  (SYNC_DEBUG_BO / ATTACH/DETACH_DEBUG_BO), ERT_CMD_CHAIN →
  `aie2_cmdlist_multi_execbuf`, `force_cmdlist` →
  single-execbuf, else plain `aie2_execbuf` (§~L440).
- `aie2_cmd_submit()` (~L1136): builds fence chain, reserves
  BO fences, `drm_syncobj_add_point`, increments
  `hwctx->job_submit_cnt`.
- Wait path (~L999): `dma_fence_wait_timeout(..., MAX_SCHEDULE_TIMEOUT)`;
  context-teardown wait uses 2000 ms timeout (~L183).
- Timeout/health (`aie2_sched_job_timedout`, `aie2_set_cmd_timeout`):
  firmware health report carries version, context_id, **DPU PC**
  — the only firmware-internal PC exposed, and only on timeout.
- No other `trace_*` calls exist in this file (grep-verified):
  `amdxdna_debug_point`, `mbox_set_tail`, `mbox_set_head`,
  `mbox_irq_handle`, `mbox_rx_worker` are **defined** in the
  header but their emission sites live in other driver files
  (mailbox/context-core) outside the brief's source set — I do
  not invent their call sites.

**Numbers, with conditions:** No performance constants except
the two timeouts above (2000 ms teardown; per-cmd timeout from
hwctx config, `DRM_AMDXDNA_HWCTX_CONFIG_OPCODE_TIMEOUT` per A6).

**Gaps:** From this file alone: no DMA descriptors, no per-tile
events, no clock/power events, no ERT-internal milestones
(ctrlcode start/blockwrite/end are firmware-side, invisible
here). The mbox events' semantics (which channels carry user
jobs vs MERT management) require the out-of-scope mailbox file.

**Candidates:**
- Parser-hardening facts for xdna-trace (use case: correct
  attribution): (a) name the four `str` phases explicitly in
  output; (b) treat "sent to device" as *attempted*, pair with
  fence signaling for completion; (c) `job free` op is lossy —
  don't infer command type from it; (d) "signaling fence"
  precedes the actual signal by microseconds (handler entry,
  not completion instant).

---

## A6. amd/xdna-driver UAPI: src/include/uapi/drm_local/amdxdna_accel.h (main, fetched 2026-12-27)

**Claims:** Out-of-tree driver's userspace ABI. Note: this header
is *ahead of* upstream (contains DPT, tile-access, resource-info
queries) — divergence from A5's mainline driver is a real
possibility; conditions for any fact below = "xdna-driver main
ABI as fetched."

**Facts:**
- Ioctls (`DRM_AMDXDNA_*` 0–10): CREATE_HWCTX, DESTROY_HWCTX,
  CONFIG_HWCTX, CREATE_BO, GET_BO_INFO, SYNC_BO, EXEC_CMD,
  GET_INFO, SET_STATE, WAIT_CMD, GET_ARRAY.
- `GET_INFO` params 0–16 (incl. newer ones): AIE_STATUS,
  AIE_METADATA, AIE_VERSION, **CLOCK_METADATA**, **SENSORS**,
  HW_CONTEXTS, READ_AIE_MEM/REG, FIRMWARE_VERSION, POWER_MODE,
  **TELEMETRY**, force/frame-boundary preempt state,
  **RESOURCE_INFO**, CERT_FIRMWARE_VERSION, AUTO_COREDUMP,
  **AIE_LOAD**.
- Sensor struct (`amdxdna_drm_query_sensor`): label, input, max,
  average, highest, status, units, `unitm` (×10^unitm), type ∈
  {POWER=0, COLUMN_UTILIZATION=1, TEMPERATURE=2}. This is the
  ABI behind a userspace power/clock sidecar — but it is a
  *polling snapshot* ABI: nothing timestamps samples; cadence
  is entirely the poller's (hence "sampled every 250 ms" in
  xdna-trace = tool choice, not kernel guarantee).
- Clock struct: `mp_npu_clock` + `h_clock`, each `{name[16],
  freq_mhz}` (`amdxdna_drm_query_clock_metadata`) — the same
  source A3 used to read 1.0/1.8 GHz peaks.
- `amdxdna_drm_query_aie_load`: `sample_duration_ms` (in),
  `load_percent`, `timestamp_ms`, `operations_per_second`,
  activity counters[] (out) — a firmware-averaged utilization
  snapshot, complementary to trace-derived busy (different
  averaging window, device-side).
- `amdxdna_drm_get_resource_info`: npu_clk_max, npu_tops_max,
  npu_task_max, npu_tops_curr, npu_task_curr, npu_curr_clk_max.
- HWCTX config: CU config (per-CU count/start/name), opcode
  timeout, FW-buf assign/remove with types {DEBUG=0, **TRACE=1**,
  DBG_Q=2, LOG=3} (`amdxdna_fw_buffer_metadata`) — i.e. firmware
  trace/log buffers *can be attached by userspace*, but their
  contents/format are firmware-defined and undocumented here.
- EXEC_CMD types: SUBMIT_EXEC_BUF / DEPENDENCY / SIGNAL with
  returned `seq`; WAIT_CMD by seq+timeout (ms). QoS classes
  REALTIME/HIGH/NORMAL/LOW with priority values 0x100…0x280.
- Telemetry header: firmware major/minor version, type, and a
  map[] from firmware context ID → driver context ID — the
  join key if firmware telemetry is ever harvested.
- DPT (dynamic partition?) state structs and AIE tile reg/mem
  access ioctls (`amdxdna_drm_aie_tile_access`, REG vs MEM/firmware-buffer
  paths) exist in this header; semantics beyond the field
  comments are not derived here.
- `amdxdna_drm_hwctx_entry`: context id, pid, start_col/num_col,
  proc name, state (IDLE/ACTIVE), NPU gen (AIE2=0, AIE4=1) —
  the QUERY_HW_CONTEXTS view of lanes.

**Numbers, with conditions:** Struct constants only (above).
Power-mode enum DEFAULT/LOW/MEDIUM/HIGH/TURBO (0–4) — cf. A3's
"turbo mode" forcing.

**Gaps:** ABI, not semantics: how firmware computes sensors/
load/telemetry, sample rates inside firmware, and whether
mainline (A5) exposes the same queries are all out of scope of
this header. FW TRACE buffer format undefined here.

**Candidates:**
- Cross-validation feature: compare trace-derived per-lane busy
  vs `QUERY_AIE_LOAD.load_percent` over the same window — use
  case: catch trace-cmd event loss (divergence = dropped events
  or clock-domain mismatch).
- Clock-at-capture disclosure from CLOCK_METADATA instead of
  peak-name assumptions (see A3 candidate).

---

## B1. Programming AMD XDNA™ NPUs with Open-source Compiler Tools: A FlashAttention Case Study — arXiv:2609.21264v1 (Sep 2026, preprint)

**Claims:** Four attention mappings (layer-by-layer DDR-spilling,
DATO streamed, IRON streamed, MLIR-AIR fused) compared on XDNA1
and XDNA2; a three-level (DDR / MemTile / compute-tile) roofline
with per-level ridge points predicts *before coding* which
mapping stops improving (§§4–5, §7).

**Facts:** Bottleneck migrates DDR-BW → on-chip (MemTile) BW →
compute as fusion increases (§6.3). On XDNA1 the streamed
mappings already clear the ridge (low ridge points) so fusion is
"nearly wasted"; on XDNA2 only the fused MLIR-AIR mapping clears
the MemTile ridge (§5.3 Table 4 at d_k=64, Seq.Len ≫ d_k; §6.3).
Cascade neighbor connections add row/column bandwidth (§2.2).

**Numbers, with conditions:** Regime predictions are categorical
(MB/NR/CB per level, Table 4), conditioned on d_k=64 and
long-sequence regime; measured rooflines validate the regimes
(Fig. 2e, §6.3) rather than quoting a single TOPS headline in
the sections read. Hardware: Ryzen AI 7040/8040 (XDNA1) and
Ryzen AI 300/400 (XDNA2) (§2.2/§6.1).

**Gaps:** Attention-specific; no driver/firmware/runtime content.

**Candidates:** Per-job "which roofline level binds" classifier
(if shape/dtype known) — use case: explain why a fused kernel
profile looks identical on XDNA1 but memory-bound on XDNA2.

---

## B2. Efficiency, Expressivity, and Extensibility in a Close-to-Metal NPU Programming Interface — FCCM '25 (arXiv:2504.18430, PDF read)

**Claims:** New IRON programmer interface (refined constructs +
extensible placement tooling + data-transformation library),
coexisting with existing IRON APIs, integrated upstream in
github.com/Xilinx/mlir-aie (Abstract; §V).

**Facts:** Evaluated on 27 IRON designs from passthrough to a
streaming vision pipeline; placement tool used by 24 of them,
data-transformation generators in 5 (§IV–V). Expressivity claim:
all designs re-expressed with consistent performance.

**Numbers, with conditions:** ~26% average SLOC reduction and
Halstead-metric decreases across those 27 designs (Abstract;
§I) — a *developer-effort* metric, host-independent; not silicon
performance.

**Gaps:** No runtime/device measurement content relevant to
profiling; performance enters only as "consistent with previous
implementations."

**Candidates:** none — knowledge only (explains why IRON-generated
workloads in the wild vary in compile-time structure; no tool hook).

---

## B3. Compilation Stages — IRON / MLIR-AIE Programming Guide (xilinx.github.io/mlir-aie/dev, fetched 2026-12-27)

**Claims:** Reference for the IRON compile pipeline from
`@iron.jit` call to XRT run (§"Compilation Stages", stages 1–4+).

**Facts:** Decoration captures generator + `CompileTime[T]`
bindings + compile/aiecc flags, builds no MLIR. Recipe freeze
(`CompilableDesign`) hashes inputs; MLIR generation runs the
generator exactly once (memoized); lowering = `aiecc.main`:
aie-opt → aie-translate → peano/chess kernel compile → link →
bootgen, emitting xclbin + insts(.bin/.elf) under
`$NPU_CACHE_HOME`, skipped entirely on (recipe-hash,
artifact-hash) cache hit. Runtime entry: `NPUKernel` wraps
`xrt::hw_context` + `xrt::kernel` + `run()`.

**Numbers, with conditions:** None (pipeline doc).

**Gaps:** Host compile-time only; nothing about on-device
execution timing, ctrlcode interpretation, or driver submission.

**Candidates:** Cache-hit/miss and recipe-hash disclosure —
use case: a "slow first job" in a trace may be compile/link
stall *before* submission; naming the stages lets a profiler
user rule that in/out. Weak-to-moderate; knowledge mostly.

---

## B4. VLIW Scheduling: Timing Is All You Need — SC26 poster (rpost313s2-file3.pdf)

**Claims:** Hand-scheduled BFP16 tensor-contraction kernel for
XDNA2 saturates a core with VMAC.F ops by solving the
5-accumulator-register constraint via time-multiplexing.

**Facts:** XDNA2 = 32 tiles, 8×4, six-issue VLIW; scheduler must
resolve nearly all pipeline hazards itself (Abstract; §I–III).
VMAC.F = 8×8×8 BFP16 MMA consuming two 576-bit tiles; only two
512-bit load units → in-register reuse forcing a 2×2 output
block (VMAC.F:load = 2:1) (§III). Standard double-buffering of
4 output tiles needs 8 accumulator registers; hardware has 5 —
solved by time-multiplexing 4 output tiles onto 2 accumulators
+ 3 for buffering (§III).

**Numbers, with conditions:** Per-tile peak 1843 GFLOPS (always-
issuing VMAC.F); array-wide 59 TFLOPS. Achieved: **1777/1843
GFLOPS from hot L1** on one tile (=96% of peak, resident
operands); **1518 GFLOPS/tile and 21.4 TFLOPS whole-NPU with
operands streamed from DRAM, pre-tiled M3840×N3840×K8192** —
5×/4.4×/2× the mlir-aie `mm_bfp.cc` kernel (§Abstract, §III–IV).
Conditions (resident vs streaming, BFP16, shape) are exactly
what make these numbers quotable per the brief's rule.

**Gaps:** Single-kernel scheduling; compiler (Peano/chess)
scheduler behavior on *other* kernels unexamined; no driver/
runtime view.

**Candidates:** Resident-vs-streaming duration ratio as a
diagnostic: same kernel shape, cold-vs-warm L1/DRAM — use case:
explain bimodal per-job durations for identical shapes.

---

## B5. STEEL: Sparsity-Aware Fused Attention for Energy-Efficient Long-Sequence Inference on AMD's XDNA™ NPU — arXiv:2607.09385v1 (Jul 2026, preprint)

**Claims:** First open sparsity-aware fused attention for XDNA;
sparsity-aware pipeline placement counters causal-mask load
imbalance/sync overhead (§§I, IV-C).

**Facts:** Evaluated on Ryzen AI 9 HX 370 (XDNA2) vs optimized
CPU/GPU baselines (§V-A, §V-D); XDNA1 latency comparison vs
prior SOTA (§V-C).

**Numbers, with conditions:** Energy **9.17× lower than CPU and
1.75× lower than GPU** (average, their attention benchmarks,
§Abstract/§V); **9.6× average latency reduction vs prior SOTA
on XDNA1**. Conditions (sequence lengths, dtypes, batch) are in
§V tables — headline ratios only quoted here as the paper's own
average claims. Preprint (v1); energy methodology (rail? model?)
not verified beyond §V-A skim — treat as paper-reported.

**Gaps:** Attention/prefill-specific; energy measurement method
opaque at skim depth; nothing on the Linux driver path.

**Candidates:** Paired energy-per-job sidecar already exists in
xdna-trace's design space; STEEL is a candidate *workload* whose
causal-mask imbalance would show as lane-utilization skew —
use case: validate per-lane busy reporting on a known-imbalanced
kernel. Knowledge-plus-benchmark-target.

---

## B6. GAMA: High-Performance GEMM Acceleration on AMD Versal ML-Optimized AI Engines — arXiv:2504.09688v2 (15 Apr 2025)

**Claims:** First comprehensive GEMM acceleration study for
Versal AIE2 (AIE-ML, not client XDNA): maximize per-AIE memory
use, custom buffer placement, staggered kernel placement to cut
stalls/routing congestion (§§I, IV).

**Facts:** AIE2 vs AIE1: larger tile memory, "2× int8 throughput,"
bf16 support (§I). Design at three levels: single kernel, pack,
full array (§IV-A/B/C).

**Numbers, with conditions:** Up to **165 TOPS int8 = 85% of
peak** and **83 TBFLOPS bf16 = 86% of peak** (full Versal array,
§Abstract/§V); throughput-efficiency gains of 8.7%/9%/39%/53.6%
vs AMA/MAXEVA/ARIES/CHARM respectively (same conditions).
**These are Versal ARRAY numbers (hundreds of tiles), not
Ryzen XDNA2 (32 tiles)** — quoting them for a laptop NPU would
be a category error; logged here with that condition attached.

**Gaps:** Different chip (Versal, PL present, PCIe-card clocks);
client-XDNA transferability limited to design ideas.

**Candidates:** none directly — knowledge only; the cautionary
condition (array size) is itself the takeaway for number hygiene.

---

## B7. From Loop Nests to Silicon: Mapping AI Workloads onto AMD NPUs with MLIR-AIR — arXiv:2510.14871v1

**Claims:** MLIR-AIR compiler framework (AIR dialect:
`air.launch/segment/herd`, `air.memcpy`, `air.channel`,
`air.token`) compiles loop nests to spatial hardware with
asynchronous dependency graphs (ACDGs), broadcast detection,
channel merge/split; runtime may reschedule herds across device
sizes (§§4–7, §9).

**Facts:** Constructs separate scheduling (launch→segment→herd),
data locality (memcpy vs channel), synchronization (token/
channel) (§5). Lowering infers dataflow/pipelining from a
dependency graph rather than explicit placement (§7.3–7.5).

**Numbers, with conditions:** GEMM up to **78.7% compute
efficiency**, "almost identical" to hand-optimized MLIR-AIE
kernels (§9.2); LLaMA-2 multi-head attention via kernel merging
(§9.3) — conditions: their GEMM shapes/hardware in §9.2.

**Gaps:** Compiler/runtime scheduling abstraction; no Linux
driver or tracepoint visibility discussion. The runtime's herd
rescheduling freedom is precisely a thing a userspace trace
*cannot* attribute to tiles below hwctx granularity.

**Candidates:** none — knowledge only (context for B1's fused
mapping; explains asynchronous token-based execution that
appears from the host as one opaque job).

---

## B8. Does A Fish Need a Bicycle? The Case for On-Chip NPUs in DBMS — CIDR '26 (p24-baumstark.pdf)

**Claims:** On-chip NPUs (oNPU) suit latency-sensitive,
small-scale in-DBMS ML (learned indexes, small models/operators);
GPUs retain advantage at scale (Abstract; §2, §5–6).

**Facts:** Four device classes compared (oNPU integrated,
oNPU PCIe/add-in, GPU, CPU) across GEMM sizes, learned-index and
LLM inference latency, transfer throughput (§§3–5, Figs. 3–6).
Crossover behavior: NPU wins small matrices/short transfers
where launch+transfer overhead dominates GPU; beyond ~512-wide
working sets exceeding on-chip SRAM, GPU wins (§5, Fig. 4–5
discussion). Multi-program co-residency opportunity noted
(serving multiple learned indexes without re-exchange, §5
Opp. 3). **Notably (§5/Fig. 6 discussion): "we report only the
Intel NPU, since the AMD drivers are not providing power
information for the NPUs, yet"** — i.e. at CIDR '26 time, the
authors found no AMD power telemetry via their stack; contrast
A6's sensor ABI in xdna-driver (see synthesis: contradiction is
stack/version-dependent, not necessarily factual).

**Numbers, with conditions:** Fig. 1: on-chip NPU INT8 TOPS
trajectory 2020–2026 (vendor-claimed peaks per device, incl.
Ryzen 7040/8700GE/Ryzen AI 9 370); §2: NVIDIA A100 624 INT8 TOPS
@600 W vs Tenstorrent Blackhole 664 TOPS @300 W as efficiency
context. Device-experiment numbers are in Figs. 3–6 with
size-dependent crossovers as above; no single headline latency
quoted here without its size condition.

**Gaps:** DBMS-operator scope; AMD measurements via their
chosen stack (OpenVINO noted for Intel iGPU §5); power gap
(above) means no AMD energy conclusions from this paper.

**Candidates:** Small-job overhead lens: for tiny jobs, launch +
transfer + mailbox can dominate device time (paper's crossover
finding) — use case: a per-job fixed-overhead intercept estimate
in `report` tells users when "the NPU is slow" really means
"the path to the NPU is slow." (Converges with A1's overhead
term and A5's handler-entry placement.)

---

## Synthesis: what userspace trace can measure vs only model

Across all 14 sources, the boundary is sharp and consistent.
**Measurable from userspace** (A5/A6, corroborated by A4's
architecture): per-job lifecycle timing at four driver-emitted
phases (`job run` → `sent to device` → `signaling fence` →
`job free`, keyed by fence context/seqno + hwctx name), mailbox
tail/head and IRQ/RT-worker events (definitions in-tree; call
sites outside this brief's file set), the firmware round-trip
bracket per job (mbox events + 1 IRQ ≈ 1 job, cf. README's
observed 1.00 IRQ/job), per-hwctx/per-process attribution
(hwctx name + pid-bearing entries), and — by polling, not
tracing — clock frequencies, power/temperature/column-utilization
sensors, firmware-version and AIE-load snapshots (A6;
A3's methodology depends on exactly this). **Model-only**
(every paper A1–A3, B1, B4–B7 agrees implicitly): everything
inside the job — DMA issue vs compute issue, L1/L2/DRAM level
occupancy, bank conflicts, VLIW slot fill, broadcast reuse,
ctrlcode `XAIE_IO_BLOCKWRITE` pacing (A4), ERT-internal stalls,
and the split of a job's duration among DRAM bandwidth, MemTile
bandwidth, and MAC throughput. The papers unanimously treat
that interior as something to *derive* (roofline max-of-levels,
A1 Eq. 3; tile-cost inequalities, A2; three-level ridge points,
B1) because no OS-visible counter exposes it — the only
firmware-internal datum userspace ever sees is post-mortem
(DPU PC in the timeout health report, A5) or unformatted
(firmware TRACE/LOG buffers, A6). Two corpus-internal tensions
worth flagging rather than resolving: (1) B8 reports AMD drivers
providing no NPU power information, while A6's xdna-driver
header defines a full sensor ABI (POWER/COLUMN_UTILIZATION/
TEMPERATURE) — most plausibly a stack/version difference
(out-of-tree xdna-driver vs the mainline/OpenVINO path B8 used),
and exactly the kind of discrepancy a `doctor`-style capability
probe settles empirically per machine; (2) peak-TOPS arithmetic
varies by clock assumption (A3: 48.36 TOPS @1.8 GHz XDNA2-param;
A1/B4: ~50/59 TFLOPS-class figures under different dtype/clock
bases) — percentages-of-peak across papers are therefore not
commensurable without restating clock + dtype, which is why this
pass logs every number with its conditions. The practical
consequence for xdna-trace: its durable edge is the *bracket*
— exact per-job, per-lane, per-request timing plus sampled
clock/power context — and its honest ceiling is attribution of
that bracket's interior to memory vs compute vs firmware via
fitted models (A1/A2/B1), never direct observation. Any future
"inside the job" claim in tool output should be labeled
model-derived, with the model named.
