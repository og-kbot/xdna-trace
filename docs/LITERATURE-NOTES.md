# Literature notes — xdna-trace ecosystem harvest

Tier 1 (driver substrate, refs [6][7][8]) read 2026-12-27. Purpose: ground
xdna-trace's tracepoint parser and power sampler in the primary sources they
consume, so every duration the tool reports can be traced to a documented
emission site. Method: primary sources only (kernel docs, in-tree driver
source, UAPI header); each factual claim cites a doc section or a
file:function/line-range. The FURTHER_READING.md annotations are pointers,
not truth — disagreements are logged under Errata/notes in each section.

## [6] Linux kernel accel/amdxdna documentation — status: read 2026-12-27

Sources read: `Documentation/accel/amdxdna/index.rst` (stub: title +
toctree only) and `Documentation/accel/amdxdna/amdnpu.rst` (the single
content page; kernel.org `/accel/amdxdna/index.html` renders just this
stub — the substantive text lives on the `amdnpu` sub-page).

Claims: the driver manages the AMD NPU (XDNA array + microcontroller
running firmware) for multi-user inference; covers hardware blocks,
mailbox/IPC topology, mixed spatial/temporal scheduling, host-buffer and
telemetry/error flows.

Facts (all §-cited to amdnpu.rst):

- Array geometry (§Hardware Description, "AMD XDNA Array"): each column =
  4 compute-tile rows + 1 memory-tile row; partitions are cut at column
  boundaries. Phoenix/Hawk Point = 4×5, Strix Point = 4×8. L2 pool
  (§Shared L2 Memory): 2560 KB Phoenix/Hawk, 4096 KB Strix.
- Per-column DMA engines move data between host DDR and memory tile
  (§AMD XDNA Array, §Shared L2 Memory); DMA ops are encoded in ctrlcode
  as `XAIE_IO_BLOCKWRITE` (§DMA Operation).
- Firmware split (§Microcontroller): one privileged MERT instance services
  the management (privileged) channel; one ERT instance per workload
  context executes that context's ctrlcode. Privileged channel = 1
  mailbox; each workload user channel = its own dedicated mailbox
  (§Mailboxes). Each ERT has its own MSI-X vector; MERT has one (§PCIe EP).
- Mixed scheduling (§Mixed Spatial and Temporal Scheduling): spatial
  partitions are set up/torn down dynamically; one partition may be
  exclusively bound while another is time-shared, with the microcontroller
  rewriting PASID on each rebind. Resource Solver (driver-side) decides
  (re)partitioning and spatial-vs-temporal mapping from workload hints
  (§Resource Solver); firmware enforces the binding. Concurrency caps:
  6 workload contexts Phoenix/Hawk, 16 Strix.
- Job flow (§High-level Use Flow, steps 7–11): userspace submits a command
  buffer and sleeps; driver sends it over the mailbox to ERT; ERT executes
  ctrlcode (kicking DMAs while the array runs); end-of-ctrlcode raises
  MSI-X → driver wakes the waiter.
- Per-context 64 MB host instruction buffer, PASID-protected, mapped into
  both ERT and workload userspace (§Per-context Instruction Buffer).
- Telemetry (§Telemetry): firmware reports L1 interrupt / DMA / deep-sleep
  counters via MERT — counters exist, but no per-job attribution channel
  is documented.
- Usage stats (§amdxdna-usage-stats): engine busy-ns plus heap/internal/
  external alloc counters per DRM client — host-side accounting, not
  per-job device timing.

Gaps: the doc gives no per-job DMA byte counts, no per-op compute counts,
no tile-occupancy or ERT-execution breakdown, and no documented mapping
from a job's wall time to DMA-vs-compute-vs-firmware shares. Telemetry
counters are aggregates snapshots, not job-scoped spans — mechanically,
nothing in this doc lets the tool split one job's latency into
memory/DMA vs firmware vs compute.

Feature candidates: none — knowledge only (this page orients; it exposes
no new event or ioctl the tool does not already use).

Errata/notes: FURTHER_READING item 4 implies several doc pages
("mailboxes, mixed spatial/temporal scheduling, process isolation" as
plural sub-pages). In-tree there is exactly one content page (amdnpu.rst);
"mailbox docs" and "scheduling docs" are sections of it, and there is no
separate process-isolation page (isolation is two subsections: column
registers + PASID, MMU-enforced firmware contexts). Minor: the annotation
says "firmware debug/trace buffer types" live "underneath" the UAPI item
[8]; the FW_BUF_DEBUG/TRACE/DBG_Q/LOG enum is indeed in the (out-of-tree,
§[8]) header, but the in-tree driver only implements ASSIGN/REMOVE_DBG_BUF
(see §[7]) — the TRACE/LOG/FW_BUF variants have no in-tree consumer.

## [7] torvalds/linux drivers/accel/amdxdna (aie2_ctx.c et al.) — status: read 2026-12-27

Sources read (master, via raw.githubusercontent): full
`drivers/accel/amdxdna/aie2_ctx.c` (1247 lines); full
`include/trace/events/amdxdna.h` (tracepoint definitions, complete);
`drivers/accel/amdxdna/amdxdna_ctx.c` (821 lines, excerpts around the
debug-point sites and the hwctx ioctls); `drivers/accel/amdxdna/
amdxdna_mailbox.c` (679 lines, excerpts around the four mbox trace
sites); `drivers/accel/amdxdna/aie2_message.c` (1273 lines — opcode
table grepped, execbuf-fill/send paths skimmed).

Claims: this is the code the tool traces. `aie2_ctx.c` owns the
drm_gpu_scheduler backend (run/free/timeout), the `xdna_job` emission
sites, hwctx lifecycle, and the seq/fence scheme; `amdxdna_ctx.c` owns
the EXEC_CMD/WAIT_CMD ioctls and the `amdxdna_debug_point` sites;
`amdxdna_mailbox.c` owns the mailbox ring + IRQ/worker path and the four
mbox tracepoints; `aie2_message.c` owns firmware message construction
(MSG_OP_* opcodes, cmdlist vs single-execbuf selection).

Facts — tracepoint inventory (COMPLETE; from amdxdna.h, the authoritative
definitions — `src/xdna_trace/parse.py` consumes exactly this surface):

1. `xdna_job`: fields `name` (str, hwctx name), `str` (str, phase label),
   `fence_context` (u64), `fence_seqno` (u64), `seq` (u64, driver job
   sequence), `op` (u32). Print fmt:
   `fence=(context:%llu, seqno:%llu), %s seq#:%llu %s, op=%u`. Four
   emission phases, all in aie2_ctx.c: `job run` (aie2_sched_job_run
   entry, ~line 404), `sent to device` (same function after successful
   post to firmware, ~line 468), `signaling fence` (aie2_sched_notify,
   ~line 232), `job free` (aie2_sched_job_free, ~line 480).
2. `amdxdna_debug_point`: fields `name` (str), `number` (u64), `str`
   (str, phase). Four emission sites, all in amdxdna_ctx.c: `job
   received` (amdxdna_drm_submit_cmd_ioctl, ~line 755; name =
   submitting process comm, number = EXEC_CMD type), `job pushed`
   (amdxdna_cmd_submit return, ~line 678; name = hwctx name, number =
   seq), `job release` (amdxdna_cmd_cleanup/job free path, ~line 586;
   name = hwctx name, number = job seq), `job returned to user`
   (WAIT_CMD ioctl return, ~line 818; name = waiter comm, number = seq).
3. `mbox_set_tail` / `mbox_set_head`: class `xdna_mbox_msg`, fields
   `name` (str, "xdna_mailbox"), `chann_id` (u32, actually the MSI-X irq
   number at the call sites), `opcode` (u32), `msg_id` (u32). `set_tail`
   fires on the send path after the message is copied into the ring and
   the tail pointer is written (amdxdna_mailbox.c mailbox send,
   ~line 290); `set_head` fires on the receive path after a message is
   consumed (mailbox_get_msg, ~line 412).
4. `mbox_irq_handle` / `mbox_rx_worker`: class `xdna_mbox_name_id`,
   fields `name` (str), `irq` (int) — channel identity ONLY, no
   id/opcode payload. `irq_handle` fires in the MSI-X ISR before the
   rx work is queued (~line 422); `rx_worker` fires at workqueue entry
   (~line 435).

Facts — job lifecycle, doorbell to fence:

- Entry: EXEC_CMD ioctl (`AMDXDNA_CMD_SUBMIT_EXEC_BUF`, type 0 — the only
  submit type the ioctl switch accepts, amdxdna_ctx.c ~line 755–772) →
  `amdxdna_cmd_submit` pins BOs, creates a dma_fence, then calls the
  backend `aie2_cmd_submit`, which assigns `job->seq = hwctx->priv->seq++`
  under `io_lock`, arms the drm_sched job, pushes it to the entity, and
  appends the out-fence to the hwctx timeline syncobj at that seq
  (`drm_syncobj_add_point`, aie2_ctx.c aie2_cmd_submit ~lines 1190–1210).
  There is NO MMIO doorbell in the in-tree path — "doorbell" exists only
  as `umq_doorbell`/`doorbell_offset`, which the in-tree create-hwctx
  path unconditionally leaves `AMDXDNA_INVALID_DOORBELL_OFFSET`
  (amdxdna_ctx.c ~lines 253, 286). Submission to firmware travels over
  the mailbox ring (memcpy_toio + tail-pointer write, amdxdna_mailbox.c
  ~lines 280–306).
- Scheduling: each hwctx gets a drm_gpu_scheduler from a device pool
  (`aie2_hwctx_sched_init`, name "amdxdna_js", credit_limit
  HWCTX_MAX_CMDS, timeout = `tdr_timeout_ms` module param, default 2000
  ms). Column placement comes from the XRS solver (`aie2_alloc_resource`:
  col_list or temporal-only all-columns + QoS hints gops/fps/dma_bw/
  latency/exec_time/priority).
- Execution selection (aie2_ctx.c aie2_sched_job_run ~lines 440–450):
  ERT_CMD_CHAIN → multi-execbuf; else `force_cmdlist` module param
  (default true) → single-execbuf; else legacy execbuf. Firmware opcodes
  built in aie2_message.c: EXECUTE_BUFFER_CF / EXEC_DPU (+ CHAIN_
  variants, NPU/PREEMPT/ELF cmdlist fills), SYNC_BO, CONFIG_DEBUG_BO,
  plus management MSG_OP_* (CREATE/DESTROY_CONTEXT, MAP/ADD_HOST_BUFFER,
  CONFIG_CU, GET_APP_HEALTH, …).
- Completion: firmware response arrives as mailbox message → ISR
  (`mbox_irq_handle`) → rx_worker → `mailbox_get_resp` dispatches to the
  job's resp handler (`aie2_sched_resp_handler` /
  `aie2_sched_cmdlist_resp_handler` / `aie2_sched_drvcmd_resp_handler`),
  which sets the ERT cmd state (COMPLETED/ERROR/ABORT/TIMEOUT) and calls
  `aie2_sched_notify`: emits `signaling fence`, bumps completed count,
  `dma_fence_signal(fence)`, releases the job semaphore slot
  (aie2_ctx.c ~lines 225–245). WAIT_CMD userspace-side completion is
  marked by `job returned to user`.
- Timeout path: `aie2_sched_job_timedout` checks TDR (2 s of no signal),
  queries app health (ctx_pc, txn_op_idx, fatal error fields), stops and
  restarts the hwctx (aie2_ctx.c ~lines 490–530).

Gaps: the substrate cannot tell us per-job DMA bytes (DMA is inside
ctrlcode executed by ERT; the driver sees only EXEC opcodes and a status
word back), per-op MAC/FLOP counts (no such field in any event), tile
occupancy (column allocation is known at hwctx setup, not per job), or
ERT-internal time split (ctrlcode fetch vs DMA wait vs compute are all
inside the `sent to device`→`signaling fence` bracket). `op` on xdna_job
is the driver-cmd opcode (SYNC/CONFIG_DEBUG_BO) or DEFAULT_IO for normal
jobs — NOT a compute-op identifier. mbox irq/worker events carry no
id/opcode, so ISR→response pairing is by channel + temporal proximity
only, never exact.

Feature candidates (each grounded in an existing, parsed-or-parseable
event; use cases named):

1. Driver-queue vs device-time split (use case: blame host overhead vs
   NPU/firmware on slow tokens) — `job run`→`sent to device` brackets
   driver submission latency; `sent to device`→`signaling fence`
   brackets firmware execution + completion. Both events are already
   parsed; only the report arithmetic is new.
2. Submit-to-completion wait attribution (use case: detect userspace
   wait-side stalls vs device stalls) — `job pushed` (submit path, has
   seq) to `job returned to user` (wait path, has seq) brackets the
   full round trip the application felt, comparable against the
   run→fence device bracket.
3. Mailbox backlog detection (use case: flag firmware-IPC queuing under
   multi-context load) — `mbox_set_tail` (send, has id/opcode) vs
   `mbox_set_head` (consumed) depth over time per channel; irq/worker
   event rate as the completion-side signal. Pairing is heuristic
   (irq events lack ids) — the report must say so.

Errata/notes: FURTHER_READING item 4 says "trace_xdna_job() fires in
aie2_sched_notify — literally the tracepoint your tool consumes." The
tracepoint fires at FOUR sites (run / sent-to-device / notify / free),
and the tool's latency core (run→signaling-fence pairs) depends on the
run-site emission as much as the notify-site one; "fires in
aie2_sched_notify" understates the surface by 3/4. "With sequence
numbers and completion fencing" is accurate (seq assigned under io_lock
in aie2_cmd_submit; fence chain via per-hwctx timeline syncobj) but the
mechanism is split across amdxdna_ctx.c (submit) and aie2_ctx.c, not
local to the notify function. "Doorbell" as a submit-path noun is
out-of-tree vocabulary: in-tree there is no doorbell write on submit
(see AMDXDNA_INVALID_DOORBELL_OFFSET above); the §[8] header's
`umq_doorbell` field is populated only by the UMQ path the in-tree
driver does not implement.

## [8] amd/xdna-driver UAPI header — status: read 2026-12-27

Source read: `amd/xdna-driver` `src/include/uapi/drm_local/
amdxdna_accel.h` in full (out-of-tree shim UAPI; DRM ioctls 0–10:
CREATE_HWCTX … GET_ARRAY).

Claims: defines the userspace contract — hwctx lifecycle, BO
management, command submit/wait, and the GET_INFO sensor/clock query
surface the tool's PowerSampler uses.

Facts:

- Hwctx lifecycle: `amdxdna_drm_create_hwctx` (in: ext, qos_p,
  umq_bo, log_buf_bo, max_opc, num_tiles, mem_size; out: umq_doorbell
  offset, handle, syncobj_handle) → `amdxdna_drm_config_hwctx`
  (param types CONFIG_CU=0, ASSIGN/REMOVE_DBG_BUF=1/2,
  CONFIG_OPCODE_TIMEOUT=3, ASSIGN/REMOVE_FW_BUF=4/5; FW_BUF types DEBUG/
  TRACE/DBG_Q/LOG with per-uC size map in `amdxdna_fw_buffer_metadata`)
  → `amdxdna_drm_destroy_hwctx`. QoS hints in `amdxdna_qos_info`: gops,
  fps, dma_bandwidth, latency, frame_exec_time, priority, user_start_col.
- Command path: `amdxdna_drm_exec_cmd` (hwctx, type ∈ SUBMIT_EXEC_BUF=0 /
  SUBMIT_DEPENDENCY=1 / SUBMIT_SIGNAL=2, cmd_handles + args arrays,
  cmd_count, arg_count; out: seq) → `amdxdna_drm_wait_cmd` (hwctx,
  timeout_ms, seq). (Note: in-tree ioctl accepts only EXEC_BUF; the
  DEPENDENCY/SIGNAL types are header surface with no in-tree submit
  consumer — see §[7].)
- BO surface: CREATE_BO (types SHARE/DEV_HEAP/DEV/CMD), GET_BO_INFO
  (map_offset, vaddr, xdna_addr), SYNC_BO (direction TO/FROM_DEVICE,
  offset, size).
- GET_INFO (`amdxdna_drm_get_info`, params 0–16) sensor+clock surface
  used by PowerSampler (`src/xdna_trace/doctor.py` _sensor_probe:
  one GET_INFO ioctl probing QUERY_SENSORS=4 then QUERY_CLOCK_METADATA=3):
  `amdxdna_drm_query_sensor` = label[64], input, max, average, highest,
  status[64], units[16], unitm (power-of-10 scale), type ∈ POWER=0 /
  COLUMN_UTILIZATION=1 / TEMPERATURE=2; `amdxdna_drm_query_clock_metadata`
  = mp_npu_clock + h_clock, each (name[16], freq_mhz). The tool records
  MP_NPU_CLOCK as npu_clk_mhz and H clock as h_clk_mhz
  (`src/xdna_trace/power.py`).
- Adjacent observability surface the tool does NOT use today:
  QUERY_HW_CONTEXTS→`amdxdna_drm_hwctx_entry` (per-context start_col,
  num_col, submissions/completions, migrations, preemptions, errors,
  txn_op_idx, ctx_pc, fatal-error fields); QUERY_AIE_LOAD (load_percent,
  operations_per_second over a sample window); QUERY_RESOURCE_INFO
  (npu_clk_max, tops max/curr, task max/curr); firmware TRACE/LOG
  retrieval via GET_ARRAY FW_TRACE/FW_LOG (+ SET_STATE FW_TRACE_STATE).

Gaps: same instrument limits as §[7] — GET_INFO yields instantaneous or
windowed aggregates (power, clocks, column utilization, load %), never a
per-job split. Nothing in the UAPI exposes per-job DMA counters, per-op
MAC counts, or ERT-internal phase timers; the FW_TRACE/FW_LOG buffers
exist as a type but their payload schema is firmware-defined, not in
this header.

Feature candidates:

1. Per-context counters join (use case: attribute migrations/preemptions
   to latency outliers on shared machines) — QUERY_HW_CONTEXTS gives
   submissions/completions/migrations/preemptions/errors per hwctx;
   sampling it around a capture explains lane interference the trace
   alone shows only as gaps. New ioctl surface for the tool, read-only.
2. AIE-load snapshot bracket (use case: sanity-check trace-derived busy%
   against the driver's own utilization input) — QUERY_AIE_LOAD
   (load_percent, operations_per_second) sampled at record start/end;
   disclosed as frame context, never fused silently.

Errata/notes: FURTHER_READING item 4 describes this header as defining
"the hwctx creation, doorbell, and firmware debug/trace buffer types
underneath" the in-tree tracepoints. Directionally right, but (a) the
header is the out-of-tree xdna-driver shim UAPI, which is a superset of
what the in-tree driver implements (FW_BUF assign/remove,
DEPENDENCY/SIGNAL submit types, UMQ doorbell have no in-tree consumer —
verified against aie2_ctx.c/amdxdna_ctx.c above); (b) "doorbell" is a
returned UMQ offset in this header, not a submit-path operation in the
traced driver. Tool work that assumes header surface = kernel behavior
will misfire; gate on `doctor`'s live probe, not the header.

## Synthesis for the memory question

At this substrate layer, a job's `sent to device`→`signaling fence`
bracket measures everything the firmware did — ctrlcode fetch, host↔L2
DMA traffic, array compute, and ERT orchestration — as one indivisible
span, with ~1 mailbox-IRQ round trip per job marking only the completion
signal, not any internal phase. The driver never sees DMA byte counts
(DMA opcodes live inside ERT-executed ctrlcode), tile-level occupancy
(column binding is per-hwctx setup state, not per-job telemetry), or
anything resembling per-op FLOP/MAC counts (`op` is a driver-cmd tag, and
GET_INFO sensors report instantaneous power/clocks, not job-scoped
energy). So this layer can tell us whether decode time is
firmware-bound (bracket dominated by the sent→fence span with idle
mailbox and flat clocks), host-bound (run→sent or pushed→returned
dwarfs the device span), or contention-bound (migrations/preemptions
from QUERY_HW_CONTEXTS coinciding with lane gaps) — but it CANNOT
resolve the sent→fence interior into memory/DMA vs compute shares.
That split needs either the firmware TRACE/LOG payloads (schema
unknown, §[8] candidate), the hardware NPU trace unit (a documented
future lane, not this substrate), or roofline-style modeling with the
XDNA2 parameters from the architecture papers — the trace gives the
measured time, the model gives the memory/compute attribution, and the
two meet only through disciplined disclosure of peaks and assumptions.

## [1] Architecture-Aware Models of AI Engines (ICPP '25) — status: read 2026-12-27

Sources read: full 10-page paper, ACM DOI 10.1145/3754598.3754612,
from the OSTI author copy (https://www.osti.gov/servlets/purl/3377165).
The ACM full-text URL returned HTTP 403 (bot-blocked); the OSTI copy is
the same ICPP '25 paper (pp. 531–540), with all tables/figures intact.
Full title is "Architecture-Aware Models of AI Engines for
High-Performance Matrix Matrix Multiplication" (Binder, Low, Low).
Scope: AIE-ML (the architecture under XDNA/XDNA2), evaluated on
Ryzen 7840HS (XDNA 1) and Ryzen AI HX 370 (XDNA 2), programmed via
IRON / MLIR-AIE.

Claims: existing CPU matrix-engine analytical models (Tukanov et al.)
are insufficient for AIE-ML because local-memory load bandwidth, not
just functional-unit latency, constrains register tiling; adding
memory-structure, channel-bandwidth, latency, and array-level
constraints yields actionable tiling/scheduling rules and near-peak
GEMM kernels. Evaluated against AMD's MLIR-AIE reference implementation.

Facts:

- Architecture parameter table (Table 1, "Hardware parameters for
  AIE-ML architectures"): XDNA / XDNA2 — R_vec vector regs 24/24;
  R_acc accumulator regs 36/40; P_tiles compute tiles 16/32;
  P_S2MM = 2/2; P_MM2S = 2/2; M_tiles memory tiles 4/8;
  M_S2MM = M_MM2S = 6/6; I_tiles interface tiles 4/8;
  I_S2MM = I_MM2S = 2/2; S channel bandwidth 4/8 B/cycle;
  R main-memory read 16/16 B/cycle; W main-memory write 16/16 B/cycle.
  Parameters sourced per paper from AIE-ML doc (AM020), compiler
  assembly inspection, or microbenchmarks.
- Compute tile (§2.1): VLIW (1 vector arithmetic + 2 load + 1 store
  units), 256-bit vector and accumulator regs; wider operands by
  grouping adjacent regs; 64 KB local scratchpad, 1 KB reserved for
  stack → 63 KB usable for matrices (§3.3.3).
- MMAC instruction table (Table 2): XDNA1 int8→int32 4×8×8 (A_v=1,
  B_v=2, C_v=4, L_MMAC=2); int16→int64 4×4×4 (1,1,4,2);
  bf16→fp32 4×8×4 (2,2,2,3). XDNA2 int8→int32 8×8×8 (2,2,8,2);
  int16 4×4×8 (1,2,8,2); bf16/bfp16 8×8×8 (2,2,8,L_MMAC="*",
  not specified). XDNA2 also adds bfp16 datapath (unused by authors).
- Memory tile (§2.2): staging area for main-memory input/output,
  broadcast/scatter/gather across compute tiles; 4D DMA addressing
  vs 3D for compute/interface tiles; 6 in + 6 out channels each.
- Interface tile (§2.3): 4/8 tiles with 2 in + 2 out channels each,
  sharing R/W main-memory bandwidth; R/W exceed one channel's S, so
  multiple streams are needed to saturate main memory.
- Analytical model inputs (all needed to predict a kernel's cycles):
  from Table 1/§2: R_vec, R_acc, P_tiles, P_S2MM, P_MM2S, M_tiles,
  M_S2MM/M_MM2S, I_tiles, I_S2MM/I_MM2S, S, R, W; from Table 2:
  MMAC shape m_v×k_v×n_v, register counts A_v/B_v/C_v, latency L_MMAC;
  dtype byte sizes T_in/T_out; local-memory capacity 63 KB; plus
  programmer-chosen/derived tiling: m_r, n_r, k_r, m_local, n_local,
  k_local, grid m_g×n_g, algorithm (Stationary C or Stationary B),
  and buffering factor (double vs single). Clock is not an input to
  the cycle equations (§3–4); §5 converts cycles to peak by assuming
  1 GHz (XDNA 1) and 1.65 GHz (XDNA 2).
- Register-tile constraints (§3.1–3.2): (m_r·n_r)·C_v ≤ R_acc;
  m_r·n_r ≥ L_MMAC; load hiding m_r·A_v + n_r·B_v ≤ m_r·n_r (Eq. 1);
  input-register capacity k_r·(m_r·A_v + n_r·B_v) ≤ R_vec (Eq. 2).
  Model conservatively ignores the 2 load units because bank conflicts
  are not explicitly controllable.
- Remote/local-memory model (§3.3): per-tile compute cycles
  m_local·n_local·k_local / (m_v·k_v·n_v) (Eq. 3); Stationary C needs
  m_local,n_local ≥ m_v·k_v·n_v·T_in / S (Eq. 4); Stationary B adds
  n_local ≥ m_v·k_v·n_v·T_in/S and k_local ≥ m_v·k_v·n_v·T_out/S
  (Eq. 5); double-buffered capacity inequalities ≤ 63 KB (§3.3.3).
- Array model (§4): grid m_g×n_g with SUMMA-style row/col broadcast;
  interface-channel pressure reduced by staging/broadcast/scatter/
  gather through memory tiles (§4.2); main-memory constraints Eq. 6–10;
  Stationary B is only usable when K < k_local under ObjectFIFO.
- Could the model attribute a measured latency to memory-bound vs
  compute-bound? In principle yes, but only if the measured kernel's
  tiling/grid/algorithm/dtype are known: compute Eqs. 3/6–9 give a
  compute-time lower bound, while Eqs. 4/5/7/10 give channel/main-memory
  time lower bounds; the larger term identifies the binding resource.
  From trace alone (job duration, no shape/tiling/dtype) it cannot:
  xdna-trace does not observe M/K/N, dtype, m_r/n_r/k_local, grid,
  or Stationary C/B choice. It also predicts cycles, not ERT/firmware/
  dispatch overhead; comparing to measured job spans therefore bounds
  the array part only.

Numbers, with conditions (all from [1]; hardware = Ryzen 7840HS
"XDNA 1" / Ryzen AI HX 370 "XDNA 2"; clock = 1.0 GHz / 1.65 GHz
assumed for peak conversion, §5):

- Table 1 parameter deltas: compute tiles 16→32; memory tiles 4→8;
  interface tiles 4→8; accumulator regs 36→40; channel bandwidth S
  4→8 B/cycle; main-memory R/W 16→16 B/cycle (unchanged).
- Table 2 MMAC throughput shapes/latencies: as listed above; note
  XDNA2 bf16 L_MMAC not reported.
- Register-tile validation (Fig. 2, §5.1): k_local=256, single compute
  tile, kernel efficiency = MMAC count / measured cycles; model-valid
  green-border register tiles achieve 91–97% of peak MMAC throughput
  (caption). Drops occur when output registers exceed R_acc; XDNA1
  int8/bf16 with m_r=1 or n_r=1 fall to ~half throughput due to
  two-load bandwidth, not observed on XDNA2 (512-bit loads).
- Abstract headline accuracy: "up to 95% of compute peak" with data
  in local memory and "above 90%" with data in main memory. The body
  tabulates only selected cases (no 90%+ main-memory table in §5);
  treat the main-memory figure as an abstract-level claim.
- Single-tile remote-memory validation (Fig. 3, §5.2): int16, M≈N≈512
  varying K=k_local, K=64..512, timed on host CPU, main memory assumed
  not the bottleneck; Stationary C/B curves show memory-boundedness
  for small tiles and larger-K gains for model-chosen tiles.
- Small-K MMM (Fig. 4, §5.3.1; wall/attained peak vs shape; XDNA1
  4×4 compute grid; XDNA2 2×16 grid): XDNA1 K=64 → up to 24% peak
  int8, 25% bf16; K=128 → 50% int8/bf16, 89% int16; K=256 → 94%
  int16, 82% int8, 89% bf16 (peak = 1 MMAC/cycle/core, all cores).
  XDNA2 in §5.3.2 at local tile 120×64×64 reaches ~48% of peak.
- Square MMM (Fig. 5, §5.3.2; XDNA1 4×4 grid, XDNA2 4×8 grid):
  XDNA1 chosen m_local=n_local=96, k_local=56; XDNA2 240×4×120
  hits Eq. 7 constraints only with k_local=4 (poor compute amortization),
  while half-size 120×64×64 gives ~48% peak.
- Evaluation stack (§5): MLIR-AIE, Ryzen AI Software v1.3.1, XRT
  v2.19; measurement method for Fig. 2–5 not fully specified in paper
  (Fig. 2 reports modeled/measured MMAC-per-cycle efficiency; no
  warmup protocol stated). Peak basis: 1 MMAC/cycle per core, all
  cores used, at 1.0/1.65 GHz.

Gaps: no ERT/command-processor, DMA descriptor, or firmware timing in
the model; no dispatch/host overhead; no measured model error table
against real kernel latencies (accuracy is expressed as % of compute
peak); no LLM attention/decoder shapes; no hardware counters or trace
unit used; memory-system model treats main memory as aggregate R/W
B/cycle, not DRAM latency/NoC contention, and flags this as future work
(§6). Model needs shape/dtype/tiling metadata xdna-trace does not see.

Feature candidates:

1. Optional roofline-bound annotation for correlated captures (use case:
   explain why a job's latency changes across models/quantization) —
   if the user supplies dtype and layer GEMM dims (M,K,N) as workload
   metadata, compute a disclosed cycle lower bound from Table 1/Table 2
   and classify memory-bound vs compute-bound; never inferred from
   trace alone, always labeled external-metadata-derived.
2. "Shape-vs-duration" sanity check in report (use case: flag jobs far
   above the array roofline lower bound as orchestration/scheduling
   overhead candidates) — same metadata input; residual = measured
   sent→fence minus max(compute_bound, memory_bound) per job, with the
   model's omissions (firmware, NoC, DRAM latency) disclosed as the
   explanation for positive residuals.
3. Frame disclosure of peak assumption (use case: make any future
   %-of-peak figure honest) — adopt Table 1 peak basis (cores × MMAC/
   cycle × clock) alongside clock distribution; directly aligned with
   FRAME-SPEC's "not FLOPs-vs-peak" caveat.

Errata/notes (vs FURTHER_READING [1] annotation): the annotation's
parameter delta matches Table 1 exactly (compute tiles 16→32, memory
tiles 4→8, acc regs 36→40, channel bandwidth 4→8 B/cycle), with two
nuances: (a) "compute tiles 16" is the model's usable tile count, not
the physical XDNA core count — [2] §3.1 and the kernel doc give XDNA a
4×5 = 20-core array, and [2] §4.2.1 explains the last column has no
ShimTile so 4×4 is used; the paper's Table 1 silently encodes that
16-tile usable grid. (b) "roofline-style models" is loose: the paper
is an inequality-based analytical tiling/bandwidth model, not a
roofline plot; its accuracy is "91–97% of peak MMAC throughput" for
the register-tile model (Fig. 2) and "up to 95% local / >90% main
memory" in the abstract, not a general per-kernel latency predictor.
Paper title is longer than the annotation's short title. The ACM page
is bot-blocked; this read was the OSTI PDF author copy.

## [2] GEMM Across Ryzen AI Generations (arXiv) — status: read 2026-12-27

Sources read: full HTML v1 of arXiv:2512.13282
(https://arxiv.org/html/2512.13282v1), submitted 2025-12-15; arXiv
lists only v1. Actual title: "Striking the Balance: GEMM Performance
Optimization Across Generations of Ryzen™ AI NPUs" (Taka, Roesti,
Melber, Vasireddy, Denolf, Marculescu; UT Austin + AMD). To get the
mechanical trace-unit access path, followed the paper's own refs to
the MLIR-AIE programming guide §4a/§4b ("Timers" and "Trace",
Xilinx/mlir-aie main branch) and noted where the paper itself is silent.

Claims: a common analytical + profiling methodology optimizes GEMM on
XDNA and XDNA2; tiling is chosen by single-core compute/DMA inequalities
and then balanced against system-level DRAM bandwidth; exploiting
multi-dimensional DMA layout transforms, contiguous k_mt loads, output
stationary mapping, and overlapped BD reconfiguration reaches
state-of-the-art int8/bf16 GEMM throughput on both generations.

Facts — data movement / command-processor model:

- Architecture (§3.1, Fig. 1): XDNA 20 compute cores in 4×5 array;
  XDNA2 32 cores in 4×8; CompTile L1 = 64 KB/tile; MemTile L2 =
  512 KB/tile; ShimTiles form the DRAM interface row; DMAs exist in
  all tile types, connected via configurable stream switches; an
  on-chip command processor schedules/orchestrates data movement and
  kernel/switch/DMA (re)configuration at runtime. (No command-processor
  instruction set or driver interface is documented.)
- DMA channels (§3.2): CompTile and ShimTile each have 2 MM2S + 2 S2MM
  channels; MemTile has 6 MM2S + 6 S2MM. Source MM2S reads memory and
  pushes to stream switches; destination S2MM writes stream to memory.
  Transfers are programmed as buffer descriptors (BDs) containing
  size, addresses, and lock acquire/release; hardware lock units
  synchronize DMA with cores/DRAM. CompTile/ShimTile support 3D
  addressing, MemTile supports 4D; address generation is at 32-bit
  granularity, so sub-32-bit element layout changes need core shuffle
  instructions (§4.3).
- Measured job-shape explanation (§4.2–4.4, Fig. 3, 5): output-stationary
  mapping; inputs double-buffered in L1 and L2, output C single-buffered
  in L1; A broadcast across array rows, B across columns; MemTiles
  stage/broadcast inputs and gather four output C tiles per column before
  ShimTile write-out (MemTiles have 6 S2MM channels vs ShimTile 2).
  Each ShimTile has a sequential input task queue and 16 BDs; a BD task
  emits a completion token the command processor waits on to synchronize
  DRAM transfers (§4.4). Steady-state design keeps 15/16 BDs live and
  reconfigured retired BDs only after output-BD completion.
- Single-core model (§4.5.1, Eqs. 1–5): C_comp = m_ct·k_ct·n_ct /
  (eff·peak_MACs); CA_comm/CB_comm = tile bytes / DMA_BW; compute-bound
  constraint C_comp ≥ {CA_comm, CB_comm}; L1 capacity with 63 KB
  usable (64 KB − 1 KB stack), double-buffered A/B + single-buffered C.
  System model (§4.5.2, Eqs. 6–10): DRAM reads A_mem = M·K·N·ty(A)/
  (n_ct·n_cols), B_mem = M·K·N·ty(B)/(m_ct·m_rows), C_mem = M·N·ty(C);
  T_comp = 2·M·K·N/(eff·peak_TOPS); T_mem = (A_mem+B_mem+C_mem)/DRAM_BW;
  optimum at T_comp ≈ T_mem (inverse compute/memory trade-off).

Facts — hardware trace unit (mechanical, as used/documented in the
paper's cited source):

- What the paper actually says (§5.1): "Performance is assessed via
  hardware profiling utilizing the NPU trace unit [AMD 2025t = AM020;
  AMD 2025s = MLIR-AIE §4b], thereby enabling cycle accurate
  measurements." That is the entire method description in the paper;
  it uses this for single-core GEMM tables/figures, not for the
  whole-array sweeps. Whole-array results (§5.2) use host wall-clock
  average of 100 runs (includes OS overhead, NPU dispatch, etc.).
- Access path per the cited MLIR-AIE §4b guide: trace is a design/
  compile-time feature, not an amdxdna ioctl, tracefs event, or
  post-hoc driver hook. In IRON you mark workers/tiles (Worker(...,
  trace=1) or prog.enable_trace(trace_size, workers=[...],
  memtile_events=..., shimtile_events=...)); this lowers configuration
  writes (trace control registers per tile, packet routing through
  stream switches to a ShimTile DMA, ShimTile DMA writing to DDR)
  into the design's lowered `input_with_addresses.mlir`. On the host,
  XRT allocates a host buffer BO for trace (appended as a trailing
  runtime_sequence arg, or reuse_output_buffer into the tail of the
  last output buffer), host code syncs it FROM_DEVICE after the kernel
  run, writes raw `trace.txt`. A Python parser (`aie.utils.trace.
  parse.py --input trace.txt --mlir input_with_addresses.mlir --output
  trace.json`) decodes raw packets using the lowered register-write
  MLIR, emits Chrome-trace/Perfetto JSON.
- Granularity/output: cycle-accurate hardware event stream per traced
  tile; selects 8 core-tile events per core tile (e.g. INSTR_EVENT_0/1,
  INSTR_VECTOR, MEMORY_STALL, STREAM_STALL, LOCK_STALL, ACTIVE, plus
  PortEvent PORT_RUNNING/IDLE/STALLED/TLAST on 8 monitor slots), plus
  memtile/shimtile event lists; two core encoding modes: EventTime
  (cycles/intervals, default) and EventPC (program counter, order-only
  instant events, no cycle summary). Output is cycle timestamps and
  event/port IDs, parsed to per-tile Perfetto tracks.
- Restrictions (guide §4b + paper implications): requires the kernel/
  design to be compiled with trace enabled (so cannot attach to existing
  closed workload binaries like Lemonade/xdnn without rebuilding them);
  parser requires the exact lowered `input_with_addresses.mlir`; fixed
  trace buffer size (`trace_size`), finite preallocated DDR buffer
  (overflow/drop policy not documented in guide; guide notes empty/zero
  output if packets not routed correctly); 8 event slots per tile class
  and 8 port monitor slots; Phoenix vs Strix colshift differs (1 vs 0);
  packet flow ID must match Trace Control 1; EVENT_PC is not cycle
  timestamps. No process/job-scoped filtering is described — tracing
  covers the instrumented design's tiles.
- Measured DMA-vs-compute split evidence: the paper gives ablations, not
  a per-cycle DMA/compute breakdown. §5.2.1: on XDNA2 ~4K int8-int8,
  wall-clock attainment is ~3% below single-core-throughput-implied
  peak, attributed mainly to single-buffered C DMA at end of each K
  reduction plus small (<10% of kernel time, <0.15% of whole ~4K GEMM)
  zeroing kernel and host/dispatch overhead; verified with NPU tracing.
  §5.3.2 single-vs-double C buffer: int8-int16 XDNA2 30.77 vs 26.1 TOPS
  (+18%); XDNA 3.12 vs 2.76 TOPS (+13%). §5.3.3 overlapped vs sequential
  BD reconfiguration: XDNA2 int8-int16 30.77 vs 22.21 TOPS (28% loss
  without overlap); XDNA ~27% loss. §5.3.1 full-design reconfiguration
  latency 3.4 ms (XDNA) / 4.9 ms (XDNA2), comparable to ~4K int8-int16
  XDNA2 GEMM 5.2 ms. §5.2.1 microbenchmarked effective DRAM BW available
  to NPU ≈15 GB/s (XDNA) and ≈50 GB/s (XDNA2).
- Decode vs prefill/embedding: the paper does not benchmark LLM
  decode/prefill/embedding. It does report roofline sweeps (§5.2.3,
  Figs. 7–8): low arithmetic intensity (small/unsuitable shapes) is
  severely memory-bound; performance stabilizes after a threshold ARI;
  BB column-major is 4.8%/4.4%/0.57% faster (XDNA int8-int8/int8-int16/
  bf16) and 19.1%/25.2%/8.7% faster (XDNA2) than row-major; XDNA2
  int8-int16 ARI>1600 variability 5% col-major vs 19% row-major; §5.3.4
  explicitly leaves GEMV to future work. Hypothesis (not paper claim):
  decode's M≈1 GEMV-like GEMMs sit below the paper's GEMM sweep and
  are memory-bound (hence loader/interpretation of job time gains from
  the memory-bound regime), while prefill/embedding with larger M sit
  nearer the compute-bound plateau; the paper provides no decode job
  timings, so this mapping must be labeled hypothesis until measured.

Numbers, with conditions (all from [2]; machines: Minisforum UM790 Pro,
Ryzen 9 7940HS "Phoenix Point" = XDNA; ASRock 4×4 Box, Ryzen AI 7 350
"Krackan Point" = XDNA2; both dual-channel DDR5-5600, Ubuntu 24.04,
XRT; NPUs in turbo mode; system-level numbers are wall-clock average
of 100 runs; warmup count not stated; single-core numbers via NPU
hardware trace; BB column-major unless noted):

- Single-core top kernels (Table 1, int8/bf16, L1 94–98% of 64 KB):
  XDNA int8-int8 64×232×64 → 233.0 MACs/cycle (97% L1, 62.0 KB);
  int8-int16 64×216×64 → 217.6; int8-int32 48×280×48 → 192.0;
  bf16 64×104×64 → 112.6. XDNA2 int8-int8 64×232×64 → 450.6;
  int8-int16 64×216×64 → 419.8; int8-int32 48×280×48 → 384.0;
  bf16 48×152×48 → 158.1. (Note the same kernel size strings appear
  for both generations; paper reports per-device MACs/cycle.)
- Whole-array balanced kernels (Tables 2–3, ~4K GEMM, column-major B):
  XDNA int8-int8 112×112×112 → 6.52 actual / 6.80 peak TOPS, GEMM
  4032×4032×4032; int8-int16 96×112×96 → 5.85/6.14, 4224×4032×4224;
  bf16 96×56×96 → 3.12/3.19, 4224×4032×4224. XDNA2 int8-int8
  144×72×144 → 37.35/39.52, 4032×4320×4608; int8-int16 128×72×112 →
  30.77/35.39, 4096×4320×4480; int8-int32 96×64×96 → 24.74/29.49;
  bf16 112×48×96 → 14.52/15.81, 4032×4224×4608. L2 usage 47–51%
  XDNA (Table 2) and 49–61% XDNA2 (Table 3).
- Sweep maxima (§5.2.3, matrices multiple of native size up to 8K,
  400+ points, BB col-major): XDNA up to 6.76 int8-int8, 6.05
  int8-int16, 4.57 int8-int32, 3.14 bf16 TOPS; XDNA2 up to 38.05
  int8-int8, 31.52 int8-int16, 25.31 int8-int32, 14.71 bf16 TOPS.
- Peak/clock assumptions (§5.2.1): 1.0 GHz (XDNA) and 1.8 GHz (XDNA2)
  identified via XDNA driver commands; XDNA2 int8-int16 kernel peak
  48.36 TOPS; if optimal single-core kernel used without system
  balancing, only 17.86 TOPS (~4K int8-int16) — memory-bound.
  (Note [1] used 1.65 GHz for XDNA2; different paper, different basis.)
- Microbenchmark §5.2.1: effective DRAM BW ~15 GB/s (XDNA), ~50 GB/s
  (XDNA2), imitating GEMM DRAM↔NPU traffic.
- Contiguous k_mt (§5.2.2, Fig. 6; ~4K, col-major B): XDNA bf16
  k_mt = k_ct = 56 gives 1.27 TOPS; saturation at k_mt=224; native
  GEMM 384×224×384 for bf16; XDNA2 int8-int16 k_mt=432, native
  512×432×896; non-optimized AMD example is 2.4× (XDNA) / 3.6×
  (XDNA2) slower for the Fig. 6 data types.
- Reconfiguration/overlap penalties (§5.3.1–5.3.3): full design
  reconfig 3.4 ms (XDNA) / 4.9 ms (XDNA2); single vs double C buffer
  +18% (XDNA2 int8-int16) / +13% (XDNA) on ~4K; non-overlapped BD
  reconfig −28% (XDNA2 int8-int16 22.21 vs 30.77 TOPS) and −27% (XDNA).
- Native array dimensions: XDNA2 int8-int16 native GEMM 512×432×896;
  XDNA bf16 native 384×224×384 (§5.2.2) — conditions for those GEMMs.

Gaps: no driver/ioctl/API detail for the trace unit in the paper
itself (only the MLIR-AIE §4b reference); no trace-buffer overflow or
timing-overhead characterization; no per-cycle DMA-vs-compute
attribution across the array; no decode/prefill/GEMV benchmark (GEMV
explicitly future work, §5.3.4); warmup protocol for the 100-run
averages not stated; number of timed iterations for single-core trace
measurements not stated; only two mini-PC SKUs tested; results include
host OS/dispatch overhead by design (§5.2) so cannot be compared
directly with xdna-trace's device-side sent→fence spans without
subtracting dispatch.

Feature candidates:

1. Re-instrumented hardware-trace validation lane (use case: calibrate
   xdna-trace's indivisible sent→fence bracket on controlled GEMMs) —
   not a general production capture; build a small benchmark design
   with IRON `enable_trace`, collect cycle-accurate DMA port-running
   vs vector-event timelines from an XRT buffer, and use them to bound
   how much of a production job's span is DMA vs compute on matching
   shapes; requires compiling the benchmark workload (existing
   Lemonade jobs are not traceable this way).
2. Shape-aware roofline disclosure in report (use case: separate
   memory-bound vs compute-bound tokens) — if operator supplies model
   layer dims/dtype, disclose ARI regime and arithmetic potential from
   Eqs. 6–10 with DRAM_BW and clock disclosed; label decode mapping
   as hypothesis until measured.
3. BD/command-processor pressure heuristic (use case: flag jobs whose
   shapes imply >16 ShimTile BDs or BD reconfiguration) — hypothesis
   only from paper §4.4; not observable in current tracepoints, so
   would need workload metadata; keep as a future interrogation target,
   not a report claim.

Errata/notes (vs FURTHER_READING [2] annotation):

- Title in annotation is shortened; paper is "Striking the Balance:
  GEMM Performance Optimization Across Generations of Ryzen™ AI NPUs".
  Only arXiv v1 exists (no v2).
- "They exploit the NPU's hardware trace unit for cycle-accurate
  profiling" is true only for the single-core measurements (§5.1);
  whole-array/system-level results (§5.2) use host wall-clock averages
  of 100 runs including OS/dispatch overhead. The trace unit is not a
  driver/ioctl/tracefs lane: the paper's own MLIR-AIE §4b ref shows it
  is compiled into the design (trace config lowered into the kernel,
  output routed via ShimTile DMA into an XRT host BO, then decoded by
  a parser that needs the lowered MLIR). It cannot be attached to
  arbitrary existing NPU workloads without recompiling/re-instrumenting
  them — so "possible future capture lane alongside tracefs" is
  overstated for xdna-trace's current production workloads; it is a
  benchmark/validation lane.
- "They document the command-processor-driven data movement model —
  ShimTile DMAs, MemTile L2 staging — that explains the job shapes
  xdna-trace records": the paper documents DMAs, BDs, task queues and
  MemTile staging well, but only mentions the on-chip command processor
  at architecture-overview level; it never connects that model to
  amdxdna jobs, ERT/firmware, or xdna-trace job shapes, and gives no
  command-processor instruction/API detail. Any mapping from its
  "command processor" to ERT/firmware job execution is hypothesis, not
  a paper fact.
- "systematic methodology ... using IRON" is accurate (§3.3, §4.5).
