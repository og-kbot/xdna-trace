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


## [3] Programming AMD XDNA NPUs with Open-source Compiler Tools: A FlashAttention Case Study (arXiv:2609.21264) — status: read 2026-12-27

Sources read: full HTML v1 (https://arxiv.org/html/2609.21264v1; submitted 2026-09-18; only v1 exists). Authors: Wang, Wu, Jung, Li, Rösti, Melber, Bayliss (AMD + ETH Zürich + Cornell). No fetch failure.

Claims: a four-point FlashAttention mapping ablation (layer-by-layer, DATO, IRON, MLIR-AIR) on XDNA 1 and XDNA 2 shows that where the QK^T intermediate lives (DDR vs MemTile vs compute-tile local memory + cascade) determines the binding memory level; multi-level roofline analysis explains the result and predicts which fusion step helps on which generation.

Facts:

- The four designs (§4.1–4.4, Fig. 1): (1) layer-by-layer baseline, four separate operators, DDR between stages, device fully reconfigured between operators, each operator may be dispatched multiple times at long seq length; (2) DATO streamed dataflow, query dimension partitioned across columns, K/V tiled temporally, four cores per column (score GEMM, online softmax, value GEMM, rescale), intermediates through MemTile, C=1 temporal mapping (no spatial K/V reduction); (3) IRON streamed dataflow, three-core static pipeline per column, rescale fused into value GEMM, still exchanges score tiles through MemTile at every K/V chunk; (4) MLIR-AIR fused kernel, all three stages on every compute tile, QK^T stays in compute-tile local memory, K/V partition reduced through hardware cascade, 4×4 herd per head-group (two herds = two heads in parallel on XDNA 2), Q/K share one inbound path and V the second because each tile has two inbound DMA channels, Q broadcast duplicated per column (§4.4).
- What each programming model exposes (§2.3): IRON = closest-to-metal; compute kernels assigned to explicit tiles, ObjectFifos/DMA tasks, host runtime sequences, programmer controls tiling, double buffering, layout, pipeline-stage placement. DATO = task-based dataflow: graph of tasks connected by typed Stream and Layout constructs; producer-consumer/sharding explicit; more tile binding and orchestration delegated to compiler. MLIR-AIR = loop-structure abstraction: `air.herds` for spatial loops, `scf.for` for temporal iteration, explicit `air.channels` and tokens; compiler automates device-specific lowering while spatial/temporal structure and intermediate reuse/lifetime stay visible. Critically, the authors state none of the three automatically discovers the mappings; all three capture an expert-selected mapping, and they do not claim one model cannot express another's mapping (§2.3).
- Trade-off map implied by the paper's wording and measured outcome: control over placement/DMA/buffering decreases IRON > DATO ≈ MLIR-AIR (different axes: DATO hides placement/orchestration in task-stream lowering; MLIR-AIR keeps explicit spatial loops/channels/tokens but hides device lowering); run-time interoperability is not the differentiator — the performance ordering in this study is explained by how much intermediate traffic each selected mapping removes (DDR → MemTile → compute-tile local/cascade), not by syntax (§4, §5, §6.2–6.3).
- Roofline accounting (§5): Table 2 gives per-generation DMA counts, channel counts, aggregate GB/s and ridge FLOP/B at shim, MemTile, compute-tile levels (XDNA 1: 32.0 GB/s / ridge 32.1 at shim, 96.0 / 10.7 at MemTile, 128.0 / 8.0 compute; XDNA 2: 83.2 / 101.0, 249.6 / 33.7, 332.8 / 25.2). Table 3 gives asymptotic OI bounds per strategy and memory level; Table 4 predicts regimes at dk=64. Table 5/§6.2 measures the four mappings; §6.3 validates regime predictions with roofline plots (Fig. 2). Key mechanism: XDNA 1 ridge points are low enough that staged on-chip mappings already hit compute-bound; XDNA 2's higher ridge makes MemTile bandwidth binding for IRON, so only compute-tile-local fusion clears it (§6.3, §7.2).
- Compute ceiling is derived by instruction counting, not theoretical peak (§5.2): on XDNA 2 a 64×64 K/V tile requires ~5304 instructions (of which ~3000 are softmax) for ~1.07e6 FLOPs → 202 FLOP/cycle/tile → 8.4 TFLOP/s at 1.3 GHz across 32 tiles; on XDNA 1 ~16504 instructions for ~1.06e6 FLOPs → 64.2 FLOP/cycle/tile → 1.03 TFLOP/s at 1.0 GHz across 16 tiles. This is an *attainable kernel* ceiling, not the array's MAC peak, and it includes softmax instruction cost.
- What xdna-trace can see (§6.1, Eq. 2): measured latency is end-to-end FlashAttention latency including both GEMMs, online softmax, and runtime dispatch overheads; throughput is effective-GEMM FLOPs / that latency. At the driver layer this corresponds to the outer request/job span, not the sent→fence interior. Differences in mapping should change observable job-level shape: layer-by-layer = multiple separate kernels/reconfigurations per attention invocation (more driver jobs, more hwctx/dispatch transitions and DDR round-trips); fused design = one compiled design loaded once and invoked per tile/head group (fewer jobs, different lane/duration distribution). That mapping from design to job count is a hypothesis for production captures until measured on the host NPU; the paper itself reports no driver/job trace.
- Correctness/limits: numerical stability checked for fused kernel over input variance σ=0.25–4.0 with bf16 intermediates; Pearson correlation >0.998 across sweep, MAE grows with σ^4 (§6.6, Fig. 4). Four-way comparison is only dk=64; dk=128 only fused MHA/GQA shown (§6.2, §6.5); DATO has only XDNA 1 results (Table 5 caption).

Numbers, with conditions (all from [3]; XDNA 1 = Ryzen 7 8845HS, 4×4 compute tiles, 1.0 GHz; XDNA 2 = Ryzen AI 9 HX 370, 4×8, fixed 1.3 GHz in this paper (Table 1 note says variable); bf16 I/O, bfp16 MAC on XDNA 2; GPT-2 Small attention H=12, dk=dv=64, causal; 10 warmup + 20 timed iterations, minimum latency reported, §6.1):

- Hardware table (Table 1): compute tiles 16→32; clock 1.0→1.3 GHz (fixed setting in paper); MAC 4×8×4 bf16→8×8×8 bfp16; exp LUT→vector exp2; compute tile 64 KB both; MemTile 512 KB both.
- Bandwidth ceilings/ridge points (Table 2): as listed above; XDNA 2 shim 8×2 channels = 83.2 GB/s, MemTile 8×6 = 249.6 GB/s, compute 32×2 = 332.8 GB/s; all assume 32 bits/cycle per DMA channel (§5.2).
- End-to-end FlashAttention (Table 5): XDNA 2 at seq 8192: layer-by-layer 440.8 ms / 469 GFLOP/s; IRON 123.7 ms / 1668 GFLOP/s; MLIR-AIR 62.0 ms / 3324 GFLOP/s (≈2.0× IRON); at seq 32768: 7251.7 ms / 455 vs 1828.1 ms / 1805 vs 911.1 ms / 3622 GFLOP/s. XDNA 1 at seq 2048: layer-by-layer 112.8 ms / 114 GFLOP/s; DATO 499.7 ms / 26; IRON 83.4 ms / 154; MLIR-AIR 67.7 ms / 190 (1.23× IRON); at seq 8192: layer-by-layer 3073.8 ms / 67 GFLOP/s; DATO 4854.1 ms / 42; IRON 1054.0 ms / 196; MLIR-AIR 955.2 ms / 216 (1.10× IRON).
- Headline throughput/energy (abstract, §6.4, §6.5): fused reaches 3.62 TFLOPGEMM/s end-to-end on XDNA 2 (2× IRON); 5.3–7.2× energy efficiency vs iGPU at ≥2K tokens (abstract), 6.5× vs iGPU and 31.5× vs CPU at 32K (§6.4, Fig. 3; power from profiler average device power, method not detailed beyond that); across 12 LLM configs throughput ~2.0–3.6 TFLOPGEMM/s on XDNA 2 (Table 6; dk=64 ~2.0, dk=128 ~1.8; Qwen1.5-0.5B 128K 3.70 TFLOP/s at 18.997 s).
- Compute ceiling caveat: 8.4 TFLOP/s instruction-counted ceiling on XDNA 2 vs 3.62 measured effective-GEMM TFLOP/s (the latter excludes softmax FLOPs in numerator while including its time, §6.1/§6.3); do not compare 3.62 directly to 59 TFLOPS MAC peak.

Gaps: no driver/ioctl/tracepoint or hardware-trace-unit measurement; no per-job DMA-vs-compute split; no decode/autoregressive generation, KV-cache decode, or batching (single attention block); no XDNA 2 DATO data; four-mapping comparison only at dk=64; no compile/JIT overhead accounting; no explicit power measurement methodology beyond "profiler tool"; no mapping from design choice to amdxdna job counts or hwctx lanes.

Feature candidates:

1. Job-shape fingerprint for mapping/fusion identification (use case: on a production capture, estimate whether Lemonade/FLM is running a fused single-design attention path vs a multi-kernel/layer-by-layer path) — from existing `xdna_job` events, per-request job count, inter-job gaps, hwctx lane count and duration distribution are already observable; [3] predicts fused vs unfused shapes differ qualitatively. Must be labeled a heuristic (no job-name to mapping binding), validated on controlled IRON/MLIR-AIR benchmarks (see SEP-1/SEP-3).
2. Reconfiguration-gap metric (use case: blame host/dispatch or device reconfiguration between operators) — use already-captured `job run`→`sent to device` and inter-job gaps around phase boundaries; [3] §4.1/§6.1 says layer-by-layer reconfigures device between operators and includes dispatch overhead, so gaps/extra jobs are the trace-visible signal. Grounded in existing events; report arithmetic only.

Errata/notes (vs FURTHER_READING [3] annotation):

- The annotation calls [3] "the programming-model comparison ... If you're ever deciding how applications should target this NPU, this is the trade-off map." The paper itself explicitly disclaims this: the three environments were chosen by provenance (original DATO implementation, public IRON MHA/GQA reference design, public MLIR-AIR kernel-fusion reference design) and it is "not an intended comparison of compiler abstractions" and does not claim one mapping cannot be expressed in another (§2.3). The observed gap is dominated by the *mapping/fusion level*, not an isolated compiler-API comparison.
- Not a three-way comparison on both generations: there is a fourth design (layer-by-layer baseline), and DATO only has XDNA 1 results (Table 5 caption: "DATO only reports XDNA 1 results"); XDNA 2 effectively compares layer-by-layer vs IRON vs MLIR-AIR. "Fuse until the mapping clears that ridge point" is a per-level ridge rule, not a blanket "always fuse" result (on XDNA 1 staged on-chip already compute-bound; fusion gain 1.10× at 8K).
- "DATO (task-graph)" is task-based dataflow with typed Stream/Layout constructs (§2.3), not a generic task-graph scheduler; "MLIR-AIR (loop-nest)" is correct for the IR structure but the decisive change is the fused mapping (QK^T in compute-tile memory + cascade reduction), not loop-nest syntax alone.
- The "5.3 to 7.2× energy efficiency of the iGPU at 2K tokens and above" range appears in the abstract; §6.4 only states the 32K point (6.5× iGPU, 31.5× CPU) and Fig. 3 axes are not tabulated — do not quote per-length energy ratios that are not in the text.

## [4] Efficiency, Expressivity, and Extensibility in a Close-to-Metal NPU Programming Interface (IRON, FCCM '25, arXiv:2504.18430) — status: read 2026-12-27

Sources read: arXiv HTML v1 returned HTTP 404; read full 10-page PDF (https://arxiv.org/pdf/2504.18430, v1 submitted 2025-04-25). Authors: Hunhoff, Melber, Denolf, Bisca, Bayliss, Neuendorffer, Fifield, Lo, Vasireddy, James-Roxby, Keller (AMD + UC Boulder). No fabrication; HTML failure noted.

Claims: this paper presents an updated IRON programmer interface (new top-level Python API) for close-to-metal NPU performance engineers, evaluated on 27 designs for efficiency (~26% fewer SLOC, lower Halstead metrics), expressivity (same features/performance), and extensibility (Placer interface + taplib data-transformation library). It is *not* the original IRON concept paper; it refines an existing API and coexists with it (§I, §V).

Facts:

- Close-to-metal mechanics (§II-A, §III-A, §III-B): IRON's core is the MLIR-AIE dialect; Python API is auto-generated from mlir-aie via MLIR Python bindings, with mlir-python-extras helpers; metaprogramming allows mixing Python with Python-driven MLIR op generation. IRON designs use core blocks for per-core code, external kernels compiled e.g. with Peano. `aiecc` is the primary compiler driver: takes MLIR + kernel object files, produces (a) a binary containing programs to run and (b) a sequence of instructions representing (re)configurations of the NPU to be loaded from the host at runtime. IRON executes through Xilinx Runtime (XRT); dynamic analysis uses runtime tracing mechanisms supported by hardware, but the paper says "future work" will fully support tracing configurations in the new API (§III-B, §V-3 inline_ops). Explicit data movement is mandatory on this architecture (scratchpads, locks integrated with DMAs, NoC broadcast/multicast, DMAs with buffer descriptors supporting reorder/reshape/repeat) (§II-B).
- The requested abstractions:
  - **ObjectFifo** (§III-D, §V-2): circular buffer with configurable depth; all objects share shape and dtype; allocated at compiler discretion; accesses mediated by locks via acquire/release. Designed for broadcast, sliding windows, pipeline balancing (resize depth on critical path), splitting/joining in L2, and L2 buffering via link. In the new API (§V-2): default depth 2 (ping-pong prevalence), auto-generated name, endpoints inferred; `prod`/`cons` handles (multiple `cons` = broadcast); handle methods `forward`, `split`, `join` replace link.
  - **Worker** (§V-3): new construct taking a routine (`core_fn`) and its context (`fn_args`); separates task definition from execution configuration; mirrors a thread; enables metaprogramming over dtypes/dims/distributions.
  - **Program / Runtime** (§V-3): `Runtime` represents the runtime sequence (operations `start` worker, `fill` ObjectFifo from L3 by DMA, `drain` to L3, plus `inline_ops` escape hatch for arbitrary MLIR; not arbitrary computation). `Program` composes a Runtime with a Device; `resolve_program(Placer)` generates MLIR; a Placer may resolve placement for all Placeable components.
  - **Placement interface** (§V-4): `Placeable.place(tile)`; partial placement supported with hints `AnyShim`, `AnyMemTile`, `AnyComputeTile`; `Placer.make_placement` runs during `resolve_program`; `SequentialPlacer` is 64 SLOC, assigns grid-like AIEs then memory then shim tiles to keep ObjectFifo endpoints in the same column. Used by 24/27 designs fully, 1 partially (BBlock), 2 hand-placed (ResNetConv2x, GEMM) due to resource over-allocation.
  - **taplib** (§V-5): `TensorAccessPattern` (dims, sizes, strides, offset) and `TensorAccessSequence`; access-order/access-count heat maps; "access equivalence" notion handles DMA dimension/stride constraint differences; ~560 LOC.
- Evaluation protocol/results (§VII): 27 designs (21 block/simple, 6 advanced; Table I); all expressible with new API and correct outputs; 20/27 generate identical MLIR after declaration-order control, 3 access-equivalent different DMA sizes/strides, 4 only broadcast-recipient order differs (§VII-B); ~25.53% fewer SLOC average (paper abstract rounds to ~26%), 31 SLOC average decrease; Halstead average decreases: vocabulary 4.59 (23.32%), effort 179.97 (24.82%); latency average 100 warmup + 1000 iterations per design, avg % difference between versions ~3.36%, sum of avg latencies difference <0.09% attributed to noise. Hardware/clock used for these 27 designs is not stated in the paper.
- The layering that the driver tracepoints sit beneath (cross-referencing [5] and Tier 1 [7]): IRON Python/MLIR → `aiecc` MLIR-AIE lowering → xclbin + instruction stream → XRT runtime → XRT `hw_context`/`kernel` submission → amdxdna driver `EXEC_CMD`/hwctx → `trace_xdna_job` events. [4] itself only takes the stack up to `aiecc` artifacts + "IRON interfaces with XRT"; [5] names the xclbin/insts/NPUKernel and `xrt::hw_context`; [7] shows the driver side has no MMIO doorbell in the in-tree submit path.

Numbers, with conditions (from [4]):

- 27 IRON designs; SLOC reduction 25.53% average (~26%); Halstead vocabulary −23.32%, effort −24.82%; SequentialPlacer 64 SLOC; taplib ~560 LOC; top-level API ~1,400 LOC; latency avg difference ~3.36% with 100 warmup + 1000 iterations; evaluation device/clock not reported.
- No throughput/energy numbers for NPU kernels are given; this is a programming-interface paper.

Gaps: no compilation-stage internals beyond `aiecc` in/out; no xclbin/insts/NPUKernel/hw_context/doorbell names; no hardware trace/tracepoint integration (tracing config explicitly future work in new API); no driver/ioctl behavior; no workload decode/LLM results; no device/clock disclosure for its 27-design evaluation; no per-job observability.

Feature candidates: none new directly from [4] (knowledge only). The observable mapping-to-job-shape candidate is under [3]; the artifact-provenance candidate is under [5]. This paper explains *why* an IRON workload is explicit about placement/DMA/buffering (so job shapes and durations reflect compiler/programmer choices rather than a runtime scheduler), which frames how to interpret xdna-trace job sequences.

Errata/notes (vs FURTHER_READING [4]/item 3 annotation):

- FURTHER_READING item 3 lists "CompilableDesign → xclbin → NPUKernel → XRT hw_context" as if part of the "companion: IRON paper itself, and the live MLIR-AIE compilation-stages doc". That chain comes from [5] (live doc), not [4]: [4] never mentions CompilableDesign, CallableDesign, NPUKernel, xclbin, insts, or `xrt::hw_context`; it says aiecc produces a binary + runtime configuration instruction sequence and IRON interfaces with XRT.
- [4]'s full title is "Efficiency, Expressivity, and Extensibility in a Close-to-Metal NPU Programming Interface" (FCCM 2025), not "IRON" alone; it is an update/refinement API on existing IRON, and ObjectFifo predates this paper (refined here: default depth 2, inferred endpoints, handles, forward/split/join; Worker/Runtime/Program/Placer/taplib are the new contributions).
- The annotation calls it "close-to-metal NPU programming interface" — accurate, but the paper's definition of close-to-metal is API-level explicitness (tile placement, ObjectFifo/BDs, runtime sequence, locks, scratchpads), not direct register/ISA programming; external kernels still compile via Peano, and lowering goes through MLIR-AIE/aiecc.
- [4] §V-3 says tracing configuration in the new API is future work (via `inline_ops`); the live [5] doc (2026) exposes `trace_config=` at NPUKernel construction — API evolution/drift, not a contradiction to resolve from [4] alone.

## [5] MLIR-AIE compilation stages (live dev doc) — status: read 2026-12-27

Sources read: https://xilinx.github.io/mlir-aie/dev/programming_guide/compilation_stages/ loaded directly at that URL; no redirect observed; page title "Compilation Stages - IRON / MLIR-AIE" (dev branch docs). Only live dev page read; not a frozen release spec.

Claims: reference page tracing what happens between calling an `@iron.jit` design and XRT running it on the NPU: four Python-visible objects (`CompilableDesign`, `CallableDesign`, `xclbin`/insts, `NPUKernel`) and five stages.

Facts — stage list and what each emits (§The pipeline, §Stages in detail):

1. **Decoration** (`@iron.jit` / `@compileconfig`): captures generator function, pre-bound `CompileTime[T]` values, `compile_flags` (for `aie-opt`), `aiecc_flags` (for `aiecc.main`, e.g. `--packet-sw-objFifos`); returns `CallableDesign` (`@iron.jit`) or `CompilableDesign` (`@compileconfig`). Emits nothing; no MLIR, no tool run.
2. **Recipe freeze** (`CompilableDesign`): freezes `compile_kwargs` (MappingProxyType), flag/file lists; computes `recipe_hash` (generator + reachable Python sources + kwargs + flags; cache key) and `artifact_hash` (source/object/tool-binary mtimes + target architecture; freshness key). `.specialize(**kw)` returns a new frozen object.
3. **MLIR generation** (`_generate_mlir`): runs generator exactly once per CompilableDesign; opens MLIR Context, binds `In`/`Out`/`InOut` operand types, `PerCall` placeholders forwarded through `Runtime(seq, fn_args=...)`; captures `Module` (placed or unplaced generator style), verifies, serializes to text; cached text re-parsed per call into fresh Context.
4. **Lowering** (`aiecc.main`): sequence `aie-opt` passes → `aie-translate` → Peano or Chess for kernel `.o` → linker → `bootgen` for xclbin; emits `xclbin` + `insts.bin` (and optionally `insts.elf`), cached under `$NPU_CACHE_HOME/<recipe_hash>/`; cache hit skips `aiecc` entirely when recipe_hash + artifact_hash match. Per-design cache contents include `aie.mlir`, lowered `input_with_addresses.mlir` (shim/memtile DMA addresses bound; last MLIR form before `aie-translate`), `final.xclbin`, `insts.bin`, `main.pdi` (Programmable Device Image packed by bootgen), CDO blobs (`main_aie_cdo_init/enable/elfs.bin`), tile partition/topology JSON, per-core ELF/LLVM IR/object, external kernel `.o`. Explicit artifact paths bypass cache; PDI is packed *inside* the xclbin and is not a standalone IRON runtime input.
5. **Runtime binding** (`CallableDesign.__call__`): merges call-time compile kwargs, triggers compile if needed, lazily constructs one `NPUKernel` per recipe from xclbin + insts. `NPUKernel` owns the XRT `hw_context` + `kernel` + `run()` plumbing (`xrt::hw_context + xrt::kernel + run()`; runtime loads via `pyxrt.xclbin(...)`), and is cached per recipe so subsequent calls reuse the same XRT `hw_context` and kernel objects. Tensor args are validated against the `aie.runtime_sequence` signature in `input_with_addresses.mlir` before DMAs run. Bring-your-own path: construct `NPUKernel(xclbin, insts)` directly (no recipe, no tensor-arg validation).

Where trace instrumentation enters: the only trace mention in this doc is **stage 5**: `trace_config=` is forwarded to `NPUKernel.__init__` (not to the call itself) and the cheat-sheet states it is "set at call-time, forwarded to NPUKernel.__init__ (stage 5); **not** a CompileTime[T] kwarg". The doc does not describe trace control registers, packet routing, trace buffer allocation, trace parser, or an `enable_trace`/`trace=1` compile switch. That detail lives in the MLIR-AIE §4b "Trace" guide cited by [2] (design/compile-time lowering into `input_with_addresses.mlir`, ShimTile DMA to host BO, parser needing lowered MLIR). The apparent difference (stage-5 `trace_config` here vs compile-time trace lowering in [2]) is an open question / probable API evolution; do not conflate them without checking the current API source.

Where hw_context/doorbell appears: `hw_context` appears only at stage 5, inside `NPUKernel` ("XRT `hw_context` + `kernel` + `run()` plumbing"). There is **no mention of doorbell anywhere** in this doc, and no ioctl/EXEC_CMD/driver detail. Per Tier 1 [7], the in-tree amdxdna driver has no MMIO doorbell on the submit path (`AMDXDNA_INVALID_DOORBELL_OFFSET`); submission is the mailbox ring + `EXEC_CMD`. So this doc's stack ends at XRT `hw_context`/`kernel`; the next layer down is the driver hwctx and tracepoints in [7], not a doorbell in this documentation.

Numbers, with conditions: none quantitative relevant to xdna-trace (cache/hash mechanics only; no performance claims).

Gaps: no trace packet schema, trace buffer sizing/overflow policy, or compile-time trace enable path; no XRT→amdxdna ioctl mapping or hwctx naming; no job granularity/ERT behavior; no Lemonade/FLM path (this is the bespoke IRON compile flow, not necessarily how Lemonade/FLM binaries are built — hypothesis/open question which compile/runtime path FLM uses on this host); no doorbell (by absence, consistent with in-tree driver); dev docs can drift from release.

Feature candidates:

1. Optional compile-provenance disclosure for IRON workloads (use case: reproduce/regress a custom NPU workload and tie capture to exact build) — if a user wraps an `@iron.jit` workload, record `recipe_hash`/`artifact_hash`, `xclbin`/`insts` paths, and `IRON`/MLIR-AIE version in the frame (like existing version fields); requires user-supplied metadata or wrapper, not driver introspection. Grounded in [5]'s recipe/artifact hashes and cache layout.

Errata/notes (vs FURTHER_READING [5]/item 3 annotation):

- URL loaded as given, no redirect; the page is the *dev* version of "Compilation Stages - IRON / MLIR-AIE". The annotation's chain "CompilableDesign → xclbin → NPUKernel → XRT hw_context" compresses/omits pieces: the real sequence is `@iron.jit` → `CallableDesign` (wrapping `CompilableDesign`) → MLIR module (stage 3) → `aiecc.main` → `xclbin` **plus** `insts(.bin|.elf)` (stage 4) → `NPUKernel` (stage 5) → XRT `hw_context` + `kernel` + `run()`. `xclbin` alone is not the run input; `insts` is paired, and `main.pdi` is packed inside `xclbin`, not fed back to IRON runtime.
- The annotation implies this doc covers "where trace instrumentation enters": it only documents `trace_config` being forwarded to `NPUKernel.__init__` at stage 5; there is no compile-stage trace lowering or buffer/register description in the page. The compile-time trace path described in [2] is from a different source/possibly earlier API surface; flag for verification.
- "hw_context/doorbell (or its absence in-tree, per Tier 1)": `hw_context` is present at stage 5 (XRT object); doorbell is absent from the doc and absent from the in-tree driver submit path ([7]); the UAPI `umq_doorbell` field is out-of-tree/UMQ surface, not evidence of a traced doorbell.

## [10] VLIW Scheduling: Timing Is All You Need (SC26 poster) — status: read 2026-12-27

Sources read: full 2-page poster PDF (https://sc26.supercomputing.org/proceedings/posters/poster_files/rpost313s2-file3.pdf), Tamino Steinert & Alexander Breuer, Friedrich Schiller University Jena. No fetch failure.

Claims: a hand-scheduled XDNA2 BFP16 tensor-contraction kernel saturates a compute tile's VMAC.F issue (steady state one VMAC.F per instruction) by time-multiplexing four output tiles onto two of the core's five accumulator registers; array-wide it is DRAM-bound and reaches the memory ceiling, not the compute peak. The poster is an explicit example of disclosure discipline (peak formula, tile subset, achieved vs peak/ceiling).

Facts:

- Hardware (§I): XDNA2 = 8×4 grid of 32 compute tiles above a row of 8 memory tiles and a DRAM-connected shim tile row; each compute tile is a six-issue VLIW core with 64 KiB L1 data scratchpad; one VMAC.F = 8×8×8 BFP16 matmul-accumulate; peak formula 1024 FLOP/cycle/tile (2×8×8×8) × 32 tiles at 1.8 GHz = 59 TFLOPS array-wide; benchmark device Ryzen AI Max PRO 390 at 1.8 GHz turbo.
- Scheduling mechanics (§III, Fig. 1–2): VMAC.F takes two 576-bit 8×8 BFP16 input tiles; core has two 512-bit load units; in-register reuse requires 2×2 output blocking (each input tile reused twice; VMAC.F:load ratio 2:1 > required 1.125); 8×8 FP32 output tile fills one 2048-bit accumulator register, so 2×2 block needs 4 accumulators and double buffering would need 8, but the core has only 5. Solution: time-multiplex 4 output tiles onto 2 accumulator registers using two accumulation chains offset by 2 cycles; VMAC.F has 6-cycle latency, reads accumulator in first half of cycle 4, writes in second half of cycle 6, so chains issued 4 cycles apart share a register (Fig. 2).
- Disclosure discipline (§IV, Tables I–II): explicit compute peak (1024 FLOP/cycle/tile × 32 × 1.8 GHz = 59 TFLOPS); explicit tile subset for each table (Table I = one compute tile; Table II = all 32 compute tiles); explicit achieved % of peak/ceiling; comparison baseline `mlir-aie/mm_bfp.cc` adapted to FP32 output, compiled with xchesscc from Ryzen AI Software 1.3.1, same pre-tiled M96×N80×K64 kernel shape. **Warmup/iteration count is not stated** in the poster. Shapes: kernel shape M96×N80×K64 (m2=6, n2=5, k1=8; m0=n0=k0=8); end-to-end array benchmark is pre-tiled M3840×N3840×K8192 GEMM.
- DRAM-streaming vs data-resident gap (§IV, Table I): L1-resident single tile = 1777 / 1843 GFLOPS = 96.4% of compute peak; streamed from DRAM single tile = 1518 GFLOPS = 82.4% of compute peak; mlir-aie baseline 353 (19.1%) L1 and 344 (18.7%) streamed (5× and 4.4× slower). Single-tile DMA-only measurement sustains 25.4 GB/s for this access pattern; on-device arithmetic intensity 77.6 FLOP/B → memory ceiling 1971 GFLOPS; 1518 is below that ceiling (attributed to interference with asynchronous DMA engines). Whole-array Table II: memory ceiling 386 FLOP/B × 55.3 GB/s = 21,357 GFLOPS; this work 21,352 = 100.0% of memory ceiling; mlir-aie 10,549 = 49.4% (2× slower); array is DRAM-bound vs 59 TFLOPS compute peak. L1 usage 85.5% with double-buffered inputs; four 16-KiB banks; larger output tiling would not fit two of four banks (bank-conflict risk noted).

Numbers, with conditions (all from [10]; XDNA2 Ryzen AI Max PRO 390 at 1.8 GHz turbo; BFP16 in / FP32 out; pre-tiled M96×N80×K64 kernel shape; array-wide end-to-end M3840×N3840×K8192; no warmup/iteration protocol stated; peak/ceiling formulas as above):

- Single compute tile, L1-resident: this work 1777 GFLOPS (96.4% of 1843 compute peak); mlir-aie 353 (19.1%).
- Single compute tile, DRAM-streamed: this work 1518 GFLOPS (82.4% of compute peak); mlir-aie 344 (18.7%).
- Single tile DMA-only throughput 25.4 GB/s for this access pattern; memory ceiling 1971 GFLOPS at 77.6 FLOP/B.
- All 32 compute tiles, DRAM-streamed: memory ceiling 386 FLOP/B × 55.3 GB/s = 21,357 GFLOPS; this work 21,352 (100.0% ceiling); mlir-aie 10,549 (49.4%).
- Note the two bandwidth numbers (25.4 GB/s measured single-tile DMA vs 55.3 GB/s used for array memory ceiling) are not reconciled in the poster (possibly per-tile access-pattern vs aggregate platform peak); treat 21,352 as 100% of the poster's chosen 55.3 GB/s ceiling, not a separately measured array bandwidth.

Gaps: no warmup/iteration protocol; no cycle-level breakdown; no trace unit; no memory-access model beyond one access pattern; single host/SoC; no LLM/decode workload; no source of the 55.3 GB/s figure in the poster beyond Table II; no power/energy; no comparison at equal precision beyond mlir-aie BFP16 adapted to FP32 output.

Feature candidates: none new for xdna-trace (knowledge only). Directly supports CAND-3 (any utilization percentage must disclose peak basis and, per this poster, also the binding memory ceiling) and SEP-1 (controlled kernel calibration: a hand-scheduled/known-shape kernel is a good invariant workload for comparing host wall time vs driver job spans).

Errata/notes (vs FURTHER_READING [10] annotation):

- Annotation: "a hand-scheduled kernel sustaining 1,777 of 1,843 GFLOPS on a single tile, but only 21.4 TFLOPS array-wide when data streams from DRAM." The 1,777/1,843 figure is **L1-resident** single-tile (Table I); the DRAM-streamed single-tile figure is 1,518 GFLOPS (82.4% compute peak). The array-wide 21.4 TFLOPS is 100% of the poster's own memory ceiling (386 FLOP/B × 55.3 GB/s = 21,357 GFLOPS), i.e. DRAM-bound and ~2× the mlir-aie baseline — "only" relative to 59 TFLOPS compute peak is the poster's point, but it is at its stated memory ceiling.
- Disclosure discipline is real (peak formula, tile subset, achieved vs peak/ceiling explicitly stated) but incomplete on the poster's own standard: **warmup and iteration count are absent**; [9]/PACT's 5+10 protocol is not repeated here. Do not cite [10] as an example of warmup disclosure.
- XDNA2 clock used here is 1.8 GHz turbo on Ryzen AI Max PRO 390; [3] fixes 1.3 GHz on HX 370, [14] says 1.5 GHz, [11] says 1.3–1.8 GHz depending on power mode. Peak numbers across these papers are not comparable without the clock/basis disclosed (CAND-3).
- Annotation's "peak numbers without the memory story are marketing" is an editorial take; the poster itself says the array is bound by data movement and future gains must come from moving fewer bytes or raising L1 arithmetic intensity (§V).

## [11] STEEL: Sparsity-Aware Fused Attention for Energy-Efficient Long-Sequence Inference on AMD's XDNA NPU (arXiv:2607.09385) — status: read 2026-12-27

Sources read: full HTML v1 (https://arxiv.org/html/2607.09385v1; submitted 2026-07-10; accepted IEEE COINS 2026). Authors: Jung, Singh, Melber, Denolf, Conti, Benini (AMD RAD + ETH Zürich + University of Bologna). No fetch failure.

Claims: STEEL is an open-source IRON implementation of fused prefill FlashAttention for XDNA-like NPUs: a three-stage pipeline on dedicated AIE cores with ObjectFIFO communication, MemTile 4-D DMA swizzling, causal-mask sparsity handling, and sparsity-aware pipeline placement that balances work across broadcast groups; evaluated on XDNA2 (Ryzen AI 9 HX 370) and ported to XDNA1, with large energy/latency gains vs CPU/GPU/layer-by-layer/DATO.

Facts — real workload job graph / spatial mapping (§IV, Fig. 3–4):

- Software stack (§II-B, Fig. 1): IRON library (Python designs over C++ kernels) → MLIR-AIE dialect → LLVM-AIE binaries → XRT/PyXRT runtime. XDNA2 (§II-C): 8 columns each Shim tile (DRAM interface, 2×256-bit channels, 4-D DMA) + Mem tile (512 KB multi-bank SRAM, 4-D DMA) + 4 AIE tiles; 32 AIE cores total; each AIE VLIW up to 7 instructions (scalar+vector), 64 bf16 MACs/cycle with fp32 accumulation, 64 KB L1 data memory, 16 KB program memory, 3-D tile DMA; 1.3–1.8 GHz depending on power mode.
- Pipeline/workload graph (§IV-A): 3-stage FlashAttention-2 per pipeline, each stage on one dedicated AIE core: Stage 1 computes A=QK^T (matmul_b_transposed_unswizzle), scale+causal mask, rowmax/update m; Stage 2 computes P=exp(A−m), rescaling factor, rowsum/update l; Stage 3 rescales O (scale_swizzle), accumulates P·V (matmul), normalizes O by l^-1. Inter-PE communication via ObjectFIFOs. Because matmul needs 4-D transfers and AIE-local DMA is only 3-D, MemTile DMA performs layout/swizzle. Each AIE tile tracks its (i,j) coordinates: fully masked A tiles skipped, unmasked normal, partially masked apply mask locally in Stage 2 (generalizes to windowed masks).
- Macroscale placement/data movement (§IV-B): 10 STEEL pipelines; each Mem tile has 6 ports; 10 pipelines use 42 of 48 Mem tile ports across two Mem tiles (each pipeline: 1 Q, 1 O, 2 for P swizzle = 4 ports; shared 2 ports broadcast K/V). Q distributed one tile per pipeline, O joined, K/V broadcast to all pipelines. Pipeline placement (§IV-C): uniform placement assigns contiguous Tq chunks → uneven causal sparsity across pipelines in a broadcast group and stalls (broadcast starts only when all consumers ready); sparsity-aware placement distributes consecutive rows across pipelines to equalize sparsity → paper reports 38% improvement (abstract calls it 38% latency reduction; §IV-C says "38,% speedup").
- Observability mapping to xdna-trace (hypothesis unless measured): STEEL is a single design loaded once onto the NPU (§V-B explicitly contrasts layer-by-layer baseline which loads separate GEMM/Softmax/Scale kernels and incurs context-switch costs). At the driver layer, a fused design should appear as a smaller number of NPU job dispatches (and fewer hwctx/lane transitions or kernel-reconfiguration gaps) per prefill than a layer-by-layer stack; intra-design 3-stage/10-pipeline/42-port behavior is invisible to `xdna_job` (which sees one span per driver job, not tiles/FIFOs). Job counts per token (§E3/E4) are a decode-phase construct; STEEL benchmarks prefill attention only and reports no driver job counts, so any "jobs per prefill" mapping must be measured, not inferred from the paper.
- Evaluation setup (§V-A): Ryzen AI 9 HX 370 (XDNA2; 12 Zen5 cores, RDNA 3.5 GPU); NPU XRT turbo mode at 1.8 GHz; latency averaged over 50 iterations after 25 warmups; power via AMD AGT at 50 ms sampling over 100 iterations. Benchmarks: BERT attention config 12 heads d=64 (XDNA2 layer-by-layer comparison; XDNA1 DATO comparison) and Llama3.1-1B attention config 32 heads d=64, seq 2048–32768 (energy vs CPU/GPU). Off-chip traffic in Fig. 6 is a model/estimate from the IRON/STEEL dataflows, not a hardware counter.

Numbers, with conditions (all from [11]; Ryzen AI 9 HX 370 = XDNA2 unless noted, XRT turbo 1.8 GHz, 25 warmup + 50 timed iterations, power AGT 50 ms × 100 iterations; attention configs BERT 12 heads d=64 or Llama3.1-1B 32 heads d=64 seq 2048–32768; off-chip volume is model-estimated):

- Headline speedups: 22.8× average vs layer-by-layer attention (abstract attributes to XDNA2; §V-A says results in V-B/V-D collected on HX 370, but Fig. 5 caption says XDNA1 — see errata); 9.6× average latency reduction vs DATO on XDNA1 (BERT 12 heads d=64); 38% improvement for sparsity-aware vs uniform placement.
- Energy on HX 370: 9.17× average reduction vs CPU and 1.75× vs GPU (abstract, §V-D; Llama3.1-1B attention config, seq 2048–32768; advantage grows with seq, near-peak steady state around 8192).
- Off-chip traffic model (Fig. 6, §V-B): at seq 4096, 19.4× reduction from 9.7 GB (layer-by-layer) to 0.5 GB (STEEL); single-core vs full-array comparison modeled.
- Resource footprint: 10 pipelines; 42/48 Mem tile ports; 512 KB MemTile, 64 KB L1 per AIE; up to 50 TOPS INT8 (Table I, paper-cited spec).

Gaps: prefill attention only; no autoregressive decode, KV-cache growth, token throughput, or end-to-end LLM generation; no per-job/driver trace, job counts, hwctx lanes, or tile-level timing measurement; off-chip traffic is modeled not measured; no energy/performance on Ryzen AI 7 350 (Krackan) — eval on HX 370 (Strix) and XDNA1 port; no breakdown of total latency into DMA wait vs compute vs dispatch beyond whole-kernel timing; no hardware trace unit.

Feature candidates:

1. Separate contribution/experiment: use open-source STEEL (or a smaller IRON attention design) on the host NPU as a controlled workload to validate what a fused IRON design looks like in `xdna_job` traces — measure jobs per prefill, hwctx lanes, inter-job gaps vs an unfused layer-by-layer stack; use case calibrate the "job-shape fingerprint" candidate in [3] and test whether fusion/reconfiguration is visible at driver level. Grounded in [11] §V-B's explicit layer-by-layer vs single-design contrast; requires building the workloads, not a xdna-trace code change.

Errata/notes (vs FURTHER_READING [11] annotation):

- Annotation: "STEEL — sparsity-aware fused attention on XDNA, compiled via LLVM-AIE, run under XRT/PyXRT. Useful as 'what a real workload's job graph looks like.'" Clarifications: primary target is XDNA2 (HX 370) with a port to XDNA1; the stack is IRON Python/C++ → MLIR-AIE → LLVM-AIE → XRT/PyXRT (LLVM-AIE is the binary compiler stage, not the whole stack); "what a real workload's job graph looks like" is overstated for xdna-trace: STEEL is a single-operator prefill attention benchmark with a 3-stage/10-pipeline *design* graph, not an end-to-end LLM or driver-level job sequence, and the paper reports no driver jobs/hwctx/tracepoints. There is no published job-count-per-token data in it.
- Priority claim "first open-source implementation of FlashAttention targeting XDNA-like NPUs" is in tension with the same paper citing DATO and the public IRON MHA/GQA FlashAttention reference designs ([3] evaluates them); read it as "first sparsity-aware/fused prefill formulation" at most, not established priority over DATO/IRON.
- Device attribution inconsistency for 22.8×: abstract says "on XDNA 2"; §V-A says V-B and V-D results were collected on HX 370 (XDNA2); Fig. 5 caption says "on XDNA 1". Also "38% latency reduction" (abstract) vs "38,% speedup" (§IV-C) are not the same relative baseline wording; quote as paper's headline with device caveat.
- Internal core-count inconsistency: §V-A says HX 370 has 12 Zen5 cores (24 threads); §V-D/intro says 16 Zen5 CPUs. Minor, but don't quote desktop core count as fact from this paper.
- Annotation says "on XDNA" generically; the XDNA1 port uses LUT exponentiation and one extra pipeline on last AIE core of first three columns; evaluation of the 22.8× layer-by-layer and 9.17×/1.75× energy is on HX 370 (XDNA2) while 9.6× vs DATO is XDNA1.

## [12] GAMA: High-Performance GEMM Acceleration on AMD Versal ML-Optimized AI Engines (arXiv:2504.09688v2) — status: read 2026-12-27

Sources read: full HTML v2 (https://arxiv.org/html/2504.09688v2). Authors: Endri Taka (UT Austin), Aman Arora (Arizona State). Scope: AMD Versal AIE-ML ("AIE2") VE2802, **not** Ryzen/XDNA2. All absolute numbers below are Versal-specific; only methods are candidates for transfer.

Claims: first comprehensive GEMM design for Versal AIE2; maximizes single-AIE memory utilization via custom buffer address placement, chains AIEs into packs via cascade, and scales to the full array with staggered kernel placement to avoid PLIO routing congestion; reaches 165 TOPS int8 (85% peak) and 83 TBFLOPS bfloat16 (86% peak) in simulator.

Method-transferable facts (read for method, not targets):

- Single-AIE sizing (§IV-A, Eqs. 1–6): kernel tile M,K,N chosen by compute-to-communication ratio γ = compute cycles / max(Comm_A, Comm_B, Comm_C), with comm cycles = bytes / (PLIO_width/8); memory constraint includes ping-pong doubling: M·K·in + K·N·in + M·N·out × 2 ≤ 64 KB; exhaustive search over sizes and AMD MMUL API shapes (e.g. 4×8×8, 8×8×4).
- Custom buffer address placement (§IV-A, Algorithm 1): AIE memory = 64 KB in 4 banks of 16 KB, two buffer spots per bank; rules: (a) never place ping and pong buffers of the same matrix in the same bank; (b) never in adjacent banks; (c) place A and B buffers in different banks; allocate addresses by exhaustive search; matrix C may share a bank as second buffer, shifting addresses on overflow. The key distinction is *location placement* (constrain buffer to same AIE, BufferOptLevel 0) still causes random bank fragmentation and ~14–16% KCE loss; *address placement* recovers ~12% average KCE while keeping buffers inside the AIE/pack so scaling works. Transferable concept: explicit bank-conflict-aware placement beats compiler auto-placement when buffers are physically constrained; exact bank rules are AIE-ML-bank-specific and need verification on XDNA2 before transfer.
- Pack chaining + buffer placement (§IV-B): chain 4 AIEs with cascade interface for partial-sum reduction; only last AIE outputs to PL; place the output buffers of the 4th AIE in the 3rd AIE to avoid memory stalls; buffers kept within the pack so the pack can be replicated. Cascade stalls grow with pack size (~7% KCE loss avg for pack 4); pack size choice balances efficiency vs scalability (PLIO limits).
- Array scaling and congestion avoidance (§IV-C, Eq. 7–8): replicate pack Y×G×X within geometry/resource constraints (rows, columns, AIE cores, PLIO_in ≥ Y·G + G·X, PLIO_out ≥ Y·X); use PLIO broadcast for data reuse; **staggered/zigzag kernel placement** skews kernel placement by 2 rows to avoid PLIO routing congestion in the vertical switch lanes (skew 1 still congested; skew 3 lowers array utilization; first two AIEs of alternate rows unused). Manual placement + buffer address placement also reduces compilation time ~6× (§IV-C). Transferable concept: structured staggered placement can trade a small occupancy loss for routability; the congestion source here is Versal PLIO switch routing, not XDNA2's shim/MemTile DMA/NoC, so transfer is analogical (hypothesis until tested).

Numbers, with conditions (all [12], Versal VE2802 on VEK280 board, Vitis 2024.1, **aiesimulator** (not silicon), AIE 1.25 GHz, PL 300 MHz, 128-bit PLIO, 304 engines in 8×38 grid, 64 KB AIE memory 4×16 KB banks, 512-bit cascade; metrics KCC = kernel compute cycles, KCE = theoretical/measured KCC, TE = throughput efficiency; arrays are geometric/configuration-specific — do not use as XDNA2 targets):

- Single AIE memory utilization with custom address placement: 98% int8-int32, 97% int8-int16, 100% int8-int8, 100% bf16-bf16 (Table II).
- Single AIE KCE (Table III, best MMUL size per precision): unconstrained (BufferOptLevel 9) 89/94/97/98% (avg ~94%); location-constrained (OptLevel 0) 70/75/83/85% (~16% avg drop); custom address placement 83/88/94/94% (~90% avg, recovers ~12% of loss). For int8-int32/16/8/bf16 kernel shapes (48×240×48, 64×184×64, 64×224×64, 64×96×64) and MMUL APIs 4×8×8 / 8×8×4.
- Pack of 4 AIEs (Table IV): unconstrained KCE 81/89/90/91% (avg ~88%); location-constrained ~14% loss; custom address recovers ~12% to ~86% avg; cascade stalls account for ~7% KCE reduction vs single AIE. Pack native sizes e.g. int8-int8 64×896×64.
- Full array (Table V, Y=8,G=4,X=9): 288/304 AIEs = 94.7% array utilization; 2304 memory banks = 94.7%; PLIO in 68 (60.7%), out 72 (85.7%); throughput 165 TOPS int8-int8 (85% peak), 83 TBFLOPS bf16 (86% peak), 133 TOPS int8-int32 (69% TE per §V-E); int8-int8 TE beats CHARM/ARIES by 53.6%/39%, int8-int16 beats AMA by 8.7%, int8-int32 beats MaxEVA by 9% TE (§V-E, Table VI).
- Compilation time reduced ~6× with manual placement (§IV-C).

Gaps: measurements are aiesimulator, not hardware; no memory tiles used (explicit future work §VI); input/output in PL via PLIO, not DRAM/NoC path; no XDNA2/Ryzen validation; no attention, LLM, decode, ERT/driver, or tracepoints; no per-job observability; no power/energy measurement.

Feature candidates: none for xdna-trace (knowledge only). This is compile-time/design-level placement below the driver trace visibility; useful as method reference for kernel/compiler work (e.g. xdna-prof-adjacent analysis) only if XDNA2 bank/routing behavior is independently verified.

Errata/notes (vs FURTHER_READING [12] annotation):

- Annotation: "GAMA — GEMM on Versal AIE2 (not Ryzen): the techniques transfer (buffer placement, staggered kernel placement, congestion avoidance), the absolute numbers (165 TOPS int8) do not — different array/clocking. Read for method, not targets." Directionally correct; additions: (a) all measurements are from aiesimulator, not silicon (§V-A); (b) "165 TOPS int8" is specifically int8-int8 at 85% of peak; int8-int32 is 133 TOPS (69% TE), bfloat16 is 83 TBFLOPS (86%), so don't quote 165 as generic int8; (c) "AIE2" here is Versal AIE-ML (4th-gen Versal), not the Ryzen XDNA2/AIE-MLv2 product family — the 8×38=304-engine grid, PLIO/PL fabric, 1.25 GHz clock, and PLIO routing-congestion mechanism do not exist on XDNA2's 4×8 shim/MemTile/NoC architecture; (d) "buffer placement" means specifically custom buffer *address*/bank placement (Algorithm 1), not location placement (which was worse); (e) "staggered placement" is a skew-by-2 kernel placement pattern to avoid PLIO vertical switch-lane congestion, a Versal-specific mechanism; the general concept transfers as hypothesis only; (f) the 64 KB / 4×16 KB bank structure looks similar to published XDNA compute-tile memory, but bank count/rules on XDNA2 should be confirmed from AMD docs before treating bank-rule transfer as fact.

## [13] From Loop Nests to Silicon: Mapping AI Workloads onto AMD NPUs with MLIR-AIR (arXiv:2510.14871) — status: read 2026-12-27

Sources read: full HTML v1 (https://arxiv.org/html/2510.14871v1; submitted 2025-10-16; only v1). Authors: AMD RAD + Cornell/Brown collaborators (Erwei Wang et al.). No fetch failure.

Claims: MLIR-AIR is an open-source MLIR-based compiler stack whose AIR dialect exposes spatial/temporal structure (launch/segment/herd, channels, tokens) for spatial accelerators; compiles structured loop nests to AMD NPU programs with compiler-managed tiling, broadcast, dataflow, dependency resolution, and lowering to MLIR-AIE/XRT; demonstrated on GEMM (up to 78.7% compute efficiency, near hand-optimized MLIR-AIE) and a fused LLaMA 2 MHA block in ~150 lines.

Facts — job graph / spatial mapping / trace relevance:

- AIR constructs (§5, §4): `air.launch` (offloaded region, runtime scheduler granularity/iteration space, resource lifetime), `air.segment` (reserved resource pools with optional grid), `air.herd` (group of workers executing concurrently on a grid of physical compute units + local memories; atomic scheduling; contiguous physical placement), `air.channel` (decoupled `put`/`get` stream transfers with backpressure; broadcast specified via affine sets; can cross hierarchy levels), `air.token` (async completion/dependencies, with dependency/concurrency/affinity lists). Compiler builds an ACDG of RAW/WAR/WAW dependencies as SSA tokens (§4). This makes the dataflow graph explicit at compile time; at runtime it becomes one or more driver jobs per launch/design, not one job per air operation (hypothesis for production driver trace until measured).
- Compilation stages (§7): tiling/parallelism mapping (LinAlg/SCF → `scf.parallel`/`scf.for_all` → air.launch/herd; Fig. 3 compares 1×4, 4×1, 2×2 output-stationary GEMM layouts on MLIR-AIR runtime traces: 2×2 symmetric broadcast reuse reduces stalls); broadcast detection/lowering via affine projection sets; asynchronous dependency analysis; inferring dataflow via air.channel (decouple memcpy, channel splitting for parallelized data movement, bufferization/pipelining); lowering to AMD NPU via MLIR-AIE plus runtime (XRT/ROCr for other targets).
- Execution traces: §4 says MLIR-AIR provides execution traces capturing key performance metrics during hardware execution, visualized in Chrome Tracing or Perfetto UI to analyze runtime parallelism between compute and data movement. No schema, trace buffer format, capture API, or relation to driver tracepoints is documented; it is a design/runtime-level trace lane, not the amdxdna tracefs surface. (The traces in Fig. 3 are MLIR-AIR memory-tile traces illustrating the 1×4/4×1/2×2 schedules.)
- MHA case study (§9.3, Table 3): LLaMA 2 MHA block implemented in 155 lines of high-level MLIR; components (QKV projection 16 LOC/169 µs, RoPE 37/121, matmul+invsqrt 39/283, softmax 26/115, matmul 37/146; total 155 LOC/834 µs) and fused version (155 LOC/373 µs, 2.24× speedup); **host and runtime dispatch overheads included**; KV cache implemented as loop-nested air.channel operations targeting persistent DDR, cache size 48×256 data for K and V; prototype **does not yet exploit spatial parallelism across multiple AIE cores** — single-core demonstration of fusion.
- GEMM evaluation (§9.2, §9.1): run on laptop AMD Ryzen AI 7840 NPU (XDNA1) via XRT, bf16; problem sizes 256–4096; MLIR-AIR-generated MLIR-AIE code compared against published hand-optimized MLIR-AIE matmul; up to 78.7% compute efficiency and "almost identical" performance (§9.2/abstract). Halstead Table 2 (bf16 designs): MLIR-AIR vs MLIR-AIE vocabulary/difficulty/effort: matmul 78/0.64/4713 vs 107/2.35/32040; conv2d 11/0.86/62.27 vs 36/2.87/1938.72; softmax 11/0.63/62.27 vs 18/1.92/692.85; matrix_scalar_add 14 vs 13; effort reduction >80% on complex multi-core designs.
- Relevance to decode-bound observation: [13]'s MHA numbers are single-core and dispatch-overhead-heavy (2.24× fusion gain comes from eliminating per-kernel dispatch/reconfiguration and improving locality); in xdna-trace terms fused vs unfused would change the number of driver jobs per invocation and inter-job gaps, but the paper gives no NPU driver jobs/hwctx counts and no decode/end-to-end LLM benchmark.

Numbers, with conditions (all [13]; Ryzen AI 7840 = XDNA1, via XRT, bf16; GEMM dims 256–4096; MHA LLaMA2 single-core prototype with host+runtime dispatch included; bf16 for Halstead designs; no XDNA2 results, no warmup/iteration protocol stated for GEMM or MHA in text read):

- GEMM up to 78.7% compute efficiency, performance almost identical to hand-optimized MLIR-AIE.
- LLaMA2 MHA: separate kernels 834 µs vs fused 373 µs (2.24×) with dispatch overhead included; 155 lines high-level MLIR; KV cache 48×256 K and V in persistent DDR.
- Halstead effort: matmul 4713 (AIR) vs 32040 (MLIR-AIE); conv2d 62.27 vs 1938.72; softmax 62.27 vs 692.85 (Table 2).
- 1×4 / 4×1 / 2×2 layout comparison is a runtime-trace illustration (Fig. 3), not a tabulated throughput result; 2×2 has fewer stalls due to symmetric reuse.

Gaps: no driver tracepoints/ioctl/hwctx/job counts; no trace schema/capture path for its Chrome/Perfetto execution traces; no multi-core MHA mapping (single-core prototype); no XDNA2 evaluation; no decode/autoregressive/batching; no warmup/iteration counts stated; no power/energy; no comparison to IRON on same attention kernel; no per-operation DMA-vs-compute timing.

Feature candidates:

1. Separate contribution/experiment: cross-layer trace correlation on a controlled MLIR-AIR/IRON kernel — capture the same fused vs unfused MHA/GEMM design with xdna-trace and with MLIR-AIR's Chrome/Perfetto execution trace (requires recompiling/instrumenting the design), then align driver `xdna_job` spans with design-level compute/data-movement traces to bound what lives inside one job. Use case: calibrate sent→fence interior on a known design; reinforces SEP-1 (not attachable to Lemonade). Grounded in [13] §4/§9.3 and [2] trace access path.

Errata/notes (vs FURTHER_READING [13] annotation):

- Annotation: "MLIR-AIR — a fused multi-head attention in ~150 lines via loop-nest-to-spatial mapping; the cleanest statement of the compiler-driven alternative to hand-placed IRON designs." Clarifications: the ~150 lines is 155 lines of high-level **MLIR** (Table 3), not Python/loop-nest source; the MHA prototype is **single-core** and does not exploit spatial parallelism across multiple AIE cores (§9.3), and its KV cache sits in persistent DDR — so it is a fusion/expressivity demonstration, not a full-array spatial mapping example; the loop-nest-to-spatial mapping demonstration is the GEMM case (§9.2), while MHA uses explicit air.channel/token constructs.
- "Compiler-driven alternative to hand-placed IRON" is partially misleading: MLIR-AIR still requires programmer-explicit spatial structure (`air.launch/segment/herd`, channels, tokens, placement intent); the compiler handles tiling, broadcast inference, dependency analysis, bufferization, and device lowering, not automatic design-space exploration. The paper positions AIR between Triton and MLIR-AIE, not as automatic placement.
- Performance numbers are XDNA1 (Ryzen AI 7840) only and include host/runtime dispatch overhead for MHA; the 78.7% GEMM figure is compute efficiency relative to a kernel model, not % of chip TOPS; do not compare directly with [2]/[10] XDNA2 numbers.
- The "execution traces" in §4 are a distinct trace lane (Chrome/Perfetto from MLIR-AIR runtime), not evidence of amdxdna tracepoints or hardware trace unit.

## [14] Does A Fish Need a Bicycle? The Case for On-Chip NPUs in DBMS (CIDR '26) — status: read 2026-12-27

Sources read: full 11-page PDF (https://www.vldb.org/cidrdb/papers/2026/p24-baumstark.pdf; CIDR 2026, January 18–21, 2026). Authors: Alexander Baumstark, Kai-Uwe Sattler (TU Ilmenau). No fetch failure (web_fetch succeeded; direct curl got 403 but content was read from the PDF).

Claims: on-chip NPUs (oNPUs) are a good fit for latency-sensitive, small-scale ML in DBMSs (learned indexes, learned query optimizers, small real-time ML, small LLM operators, matrix-formulated joins/aggregations) because SRAM/low-latency SoC integration avoids PCIe transfer overhead; they are poor for large models/high throughput due to limited local memory and compute. Evaluates Intel Ultra 9 295K oNPU(I), AMD Ryzen AI 9 HX 370 oNPU(A), Tenstorrent Grayskull aNPU, A100 GPU, Xeon AMX CPU using OpenVINO/IRON/PyTorch/TT-Metalium.

Facts:

- AMD XDNA2 description (§2.1): "the processing elements are VLIW cores (Xilinx Versal AIE-MLv2) running at 1.5 GHz with dedicated vector units and 64 KB of local L1 memory, arranged in a 2D compute grid. Additional memory tiles contribute 512 KB of SRAM each (L2). The detailed grid configuration is not publicly available, but it consists of 32 tiles. Based on the size of the XDNA-2 tile array in Ryzen AI devices, we estimate the total amount of on-chip SRAM in the range of 10–12 MB." Shim tiles access shared main memory (L3); up to 50 TOPS INT8 (+ internal GPU to 80 TOPS claimed); programmable DMA routing/inter-tile communication; IRON exposes memory hierarchy and dataflow, built on MLIR/LLVM, Python/C++ APIs, PyTorch/TensorFlow integration; access also via OpenVINO.
- Workload-class results (§2.2, §3, §4.1–4.3, Figs. 9–11): learned-index inference (models 30/42/340 KB on 10–240 MB datasets) lowest latency on oNPUs 0.01–0.2 ms including model transfer; DACE optimizer ~0.1 ms on oNPUs vs 0.3–0.4 ms CPU/GPU/aNPU; QF optimizer (81 MB) cannot fit/efficiently run on oNPU or aNPU, GPU wins. Real-time linear+GELU workload (seq window 12): Air (1.5 MB) oNPUs lowest latency; Elec (250 MB) GPU best. LLM operators: similarity filtering over IMDB titles using models tiny-GPT2 40 MB, random/neo GPT2 240 MB, opt-125 450 MB: oNPUs lowest latency below ~0.1 ms for smaller models; oNPU(A) fastest up to 40 MB; latency grows with model size due to limited on-chip memory and compute; aNPU competitive beyond 100 MB. This is single-pass embedding/similarity inference, **not** autoregressive decode.
- Power: in the energy-efficiency experiment (§2.2/§4, Fig. 5d), "For the oNPUs, we report only the Intel NPU, since the AMD drivers are not providing power information for the NPUs, yet." AMD oNPU(A) has no power/energy number in this paper.
- Conclusion lessons (§6): (1) ultra-low latency for small models on oNPUs; (2) small inputs still better on CPU due to invocation overhead; (3) performant inference requires INT8/FP16 to match NPU-native precision; (4) device memory limits both model size and number of concurrently loaded models → resource-aware scheduling; (5) data locality critical; (6) custom model support via vendor stacks restrictive. Hardware asks: higher interconnect bandwidth, larger local memory, higher throughput/parallel model execution for variable batch sizes.
- Relevance to xdna-trace's standing question: [14] provides external evidence that the oNPU's advantage is concentrated in small models and low-latency short requests (where data movement/system integration dominates), and that memory capacity/compute limits degrade larger models — consistent with xdna-trace's README scope ("small continuous models", decode-bound wins, embedding class equivalence-flagged) at the workload-class level, but it measures no decode token loop, no KV cache growth, no per-job timing, and no NPU energy on AMD.

Numbers, with conditions (all [14]; evaluated devices: AMD Ryzen AI 9 HX 370 oNPU(A), Intel Ultra 9 295K oNPU(I), Tenstorrent Grayskull e150 aNPU, NVIDIA A100 GPU, Intel Xeon 9462 with AMX; includes host↔device transfer times where stated; AMD clock stated as 1.5 GHz; no decode benchmark):

- Learned-index inference latency 0.01–0.2 ms on oNPUs including transfer; DACE ~0.1 ms on oNPUs vs 0.3–0.4 ms CPU/GPU/aNPU; QF 81 MB not efficiently executable on oNPUs/aNPU.
- LLM operator models 40–450 MB; oNPUs fastest below ~0.1 ms for small models, oNPU(A) fastest up to 40 MB, degradation beyond ~100 MB (aNPU/GPU favored).
- AMD oNPU spec claims in paper: 32 tiles, 1.5 GHz, 64 KB L1/tile, 512 KB L2/MemTile, "10–12 MB" estimated on-chip SRAM, up to 50 TOPS INT8 (80 TOPS with internal GPU); no power reported for AMD.
- Note the paper self-describes its LLM evaluation as "LLM-based operators ... similarity filtering ... embedding-based inference" (§4.2), not token generation/decode.

Gaps: no autoregressive decode/token throughput/KV-cache; no per-job timing, driver tracepoints, or ERT/firmware detail; no AMD NPU power/energy; numerical SRAM estimate and "grid not public" claim not derived from hardware docs; no XDNA2 tile-level microbenchmark; no launch/dispatch breakdown beyond end-to-end latency including transfers; no Ryzen AI 7 350.

Feature candidates:

1. Separate experiment/upstream-adjacent check: compare [14]'s "AMD drivers are not providing power information" with xdna-trace's GET_INFO sensor power lane on Ryzen AI 7 350 vs Ryzen AI 9 HX 370 — use case: determine whether driver-reported NPU power availability is platform/kernel-driver dependent and document the authoritative ioctl/query path in an issue or doc note. Grounded in [14] §2.2/§4 and Tier 1 [8] `QUERY_SENSORS`. Not a new xdna-trace feature unless a second host is tested; no code change implied.

Errata/notes (vs FURTHER_READING [14] annotation):

- **XDNA2 grid claim:** [14] literally says "The detailed grid configuration is not publicly available, but it consists of 32 tiles" (§2.1). This is the same claim already corrected in the [9] erratum: the grid *is* public — Tier 1 kernel docs [6] give Strix Point 4×8 columns (4 compute tiles + 1 memory tile per column), [3] Table 1 lists 4×8 = 32 compute tiles, [10] §I lists 8×4 compute tiles + 8 memory tiles, [11] §II-C lists eight columns of Shim+Mem+4 AIE = 32 AIEs. So [14]'s premise ("isn't fully public, useful calibration for how much you must reverse-engineer") should **not** be propagated: the 4×8 grid and per-column structure are documented. Whether [14] meant an internal routing/bank-layout detail is unclear; as written it is inaccurate/outdated.
- Related numbers in [14] conflict with the public geometry: 1.5 GHz (vs [3] 1.3 fixed, [10]/[2] 1.8 turbo, [11] 1.3–1.8); 10–12 MB estimated on-chip SRAM vs 32×64 KB + 8×512 KB = **6 MB** from published tile counts ([6], [3], [11]); [14] doesn't show its arithmetic. Treat the SRAM estimate as a rough paper estimate, not a geometry fact.
- Annotation calls it a "CIDR '26 workshop paper"; the PDF header says "CIDR'26, 16th Annual Conference on Innovative Data Systems Research, January 18-21, 2026" — it is the CIDR conference, not a workshop. (Title/URL correct.)
- Annotation emphasizes the AMD/XDNA2 angle, but many results are on Intel oNPU(I) because the AMD device required different frameworks (OpenVINO for Intel vs IRON for AMD) and because AMD power was unavailable; the LLM-operator benchmark is a single-pass embedding/similarity task, not decode-bound autoregressive inference. Don't cite [14] as evidence about decode time.
- [14]'s "AMD drivers are not providing power information for the NPUs, yet" conflicts with xdna-trace's working GET_INFO sensor PowerSampler on Ryzen AI 7 350 (Tier 1 [8]); likely platform/driver/version or framework-path difference — flag as hypothesis, verify if a HX 370 is available; do not conclude the sensor surface is absent.

## Synthesis for the memory question — addendum 2026-12-27 (Tiers 3–4)

Tiers 3–4 do not overturn the Tier 1–2 conclusion: `sent to device`→`signaling fence` still measures the whole firmware-executed job (ctrlcode fetch, host↔L2/DRAM DMA, array compute, ERT orchestration) as one span, and the driver still exposes no per-job DMA-vs-compute split. What Tiers 3–4 change is the *interpretation* of that span and of the job sequence around it. [3][4][5] show that everything above XRT is an explicit compile flow: IRON/MLIR-AIR/DATO choose at compile time where intermediates live (DDR vs MemTile vs compute-tile local + cascade), and that choice changes both how many driver jobs a workload becomes and which memory level inside the span is binding (shim/DRAM vs MemTile vs compute-tile bandwidth, with ridge points 32.1/10.7/8.0 FLOP/B on XDNA1 and 101/33.7/25.2 on XDNA2, [3] Table 2). So the memory question decomposes: xdna-trace can observe *which mapping class* ran (via jobs per request, hwctx lanes, dispatch gaps, duration scaling — a hypothesis pending controlled IRON/MLIR-AIR measurements, not a paper fact), while the binding on-chip bandwidth level and the DMA/compute split inside a job remain unobservable from trace alone and require compile-time metadata or a re-instrumented design trace lane ([2]/[13]/SEP-1). [10] sharpens the disclosure constraint: peak numbers are meaningless without the binding ceiling — its array-wide 21.4 TFLOPS is 100% of a 55.3 GB/s DRAM ceiling while only ~36% of its 59 TFLOPS compute peak, and it omits warmup; [11] shows a real prefill attention design whose gain is explicitly attributed to fusion/reconfiguration and MemTile-port/sparsity placement (observed off-chip volume is modeled, not measured), while [12]'s buffer-bank/staggered-placement methods are Versal-PLIO-specific and transfer only as hypotheses; [13]'s Chrome/Perfetto design traces are a separate compile/runtime lane, not a production amdxdna lane. [14] adds workload-class calibration (small models / short requests latency-bound on oNPUs, limited memory beyond ~40–100 MB) but measures no decode loop, and its "grid not public"/1.5 GHz/10–12 MB claims conflict with public XDNA2 geometry and other papers' clocks — so cross-paper peak/ceiling comparisons must carry explicit clock and basis disclosure (CAND-3) and shouldn't inherit [14]'s geometry claims. Net effect on the backlog: CAND-2 (shape/dtype metadata roofline) needs an optional *design/fusion* provenance input beside layer dims to name the binding level; [3][11]'s job-shape/fusion fingerprint and [13]'s cross-layer trace correlation are candidate experiments that need controlled workloads on the host NPU, not new tracepoints; the "can measure vs only model" line stands: trace measures job spans, counts, lanes, gaps, power/time; memory-level attribution and DMA-vs-compute shares are model/metadata territory until a recompiled instrumented trace or firmware trace payload exists.

## [W2-15] Fine-Grained Energy Assessment of ViT Operators on Hybrid SoC (Applied Sciences '26) — status: read 2026-12-27

Sources read: full open-access HTML, Applied Sciences 2026, 16(19), 9626, published 2026-09-28 (https://www.mdpi.com/2076-3417/16/19/9626; doi 10.3390/app16199626); tables read from the HTML (Table 1 platform, Table 2 operators, Table 3 routing, Table 4 intensity, Table 5 sequence sweep, Table 6 precision/architecture decomposition); Appendix A read. Data/code link given by paper: https://github.com/linkyyyyy/hx370_operator_energy. No fetch failure.

Claims: a function-level, package-power energy and time evaluation of isolated Vision Transformer operators on the AMD Ryzen AI 9 HX 370 (Zen 5 CPU, Radeon 890M iGPU, XDNA 2 NPU) with ONNX Runtime as the single backend across CPU EP (FP32 and INT8 control), DirectML EP (iGPU FP32), and Vitis AI EP (NPU XINT8 via Quark QDQ); it finds the NPU most efficient on dense GEMM/strided convolutions, the CPU on elementwise/activation/normalization and small attention matmuls, reports quantization as a net energy cost on 13 of 16 operators on the CPU control arm, and reports softmax at 26.39% of attention-core energy for 1.29% of its arithmetic at N=3136.

Facts — platform, workload, and methodology (§3, Tables 1–2):

- Platform (Table 1): HX 370, 12 CPU cores (4× Zen 5 + 8× Zen 5c, up to 5.1 GHz), Radeon 890M 16 CU up to 2.9 GHz, XDNA 2 "up to 50 TOPS INT8"; 32 GB LPDDR5x reported at 7500 MT/s (vendor-rated LPDDR5x-8000, **128 GB/s peak**); configurable TDP 15–54 W (28 W default). Software: Windows 11 25H2, ONNX Runtime 1.30.0 (12 intra-op threads, ORT_ENABLE_ALL), DirectML EP 1.15, AMD Ryzen AI Software 1.8.0 (Vitis AI EP, Quark), AMD uProf 5.3.518. **No NPU clock or power-mode disclosure** beyond the vendor 50-TOPS figure.
- Operator set (§3.1, Table 2): 18 ViT-derived operators from five ViT families measured as separable modules at average corner **N=197, D=768, 12 heads** (~0.6 MB activations, cache-resident); ffn_gemm aggregated over two shapes, qkv over three; eight operators are architecture-specific (ViT/XCiT/PvT/PoolFormer/EfficientFormer), not LLM-decode primitives. Sequence sweep (§4.2) is a separate fixed attention harness (D=768, 12 heads, FP32) at **N=49, 197, 3136**.
- Energy method (§3.2–3.3): isolated operators, one engine at a time, **package-level AMD uProf power sampled at 100 ms** under Windows; each cell = five independent windows of 5 s warmup + 30 s back-to-back loop on resident input (no host↔device transfer inside loop); E = ∫P dt over the stabilized window **minus a once-per-session idle floor**, then divided by iteration count (amortized throughput energy/time, *not* single-shot latency; ~300 samples/window; 1983 to ~1.77 M iterations/window). Inputs were made resident once before the loop; host↔device transfer excluded by construction.
- Idle-floor discipline (§3.2): main FP32 session idle 7.2 W; CPU INT8 control session three days later idled **10.9 W (+51%)**, so idle reference was drawn same-session; idle captured once at session start and not re-verified over a ~3.6 h session. Package power between repeats was **~2.3 W higher when the NPU datapath had engaged**, attributed to an NPU residual power state and *not* removed from NPU cells. Analytic P_avg × t overstated energy by **16–62%** versus measured net because it retains the ~7.2 W idle floor (largest overstatement on the NPU). Break-even ΔP for routing decisions: median 38 W; below 1 W only for depthwise_conv2d (0.9 W, already a tie); 10.9 W for patch_embed_conv2d.
- Trust flags (§3.4): sra_conv2d NPU excluded (silent CPU fallback; ~12 ms/iter vs 4.9 CPU/3.3 iGPU); attn_block_fused crashed the Vitis AI compiler on NPU; long-context attention at N=3136 did **not** compile to NPU — score matrix ~39 MB/head, ~472 MB across 12 heads exceeded the XDNA 2 tile/buffer envelope and the EP silently partitioned the quadratic attention operators to CPU; gelu iGPU cell low-trust (ORT profiler showed node on CPU EP); CPU INT8 avg_pool_token_mixer low-trust (CV ~21%).
- Routing findings (§4.1, Table 3; relative to CPU FP32 energy = 1.00; idle-subtracted): NPU wins downsample_conv2d 9.51× energy / 2.86× speed, ffn_gemm 4.47× / 1.93×, out_proj_gemm 2.89× / 1.16×, qkv_proj_gemm 2.88× / 1.14×, group_norm 1.81× / 0.90× (power-only win; throughput ~same), patch_embed_conv2d 1.57× / 0.51× (energy win, latency loss); iGPU wins avg_pool_token_mixer 1.59× / 1.85×, sra_conv2d 1.48× / 1.47×, attn_block_fused 1.33× / 1.33×; CPU wins the rest, with margins over runner-up: gelu 5.84×, softmax 4.20×, residual_add 3.36×, xcit_cov_matmul 2.54×, attn_value_matmul 2.25×, attn_score_matmul 1.76×, layer_norm 1.03× (p=0.02 near-tie); ties batch_norm (p=0.40) and depthwise_conv2d (p=0.51). Absolute spread on CPU ~477×: downsample_conv2d 0.291 J/invocation down to residual_add 0.61 mJ.
- Roofline/intensity (§4.1, Table 4, Fig. 2): bytes = inputs+weights read + output written (4 B FP32 / 1 B INT8); group_norm 0.62 FLOP/B and avg_pool_token_mixer 0.25 FLOP/B touch ~1 MB, run <10 GFLOP/s at ~10 GB/s effective bandwidth; bound by per-dispatch overhead, not compute or bandwidth; achieved engine roofs 1.1 / 2.5 / 3.1 TFLOP/s (CPU/iGPU/NPU) are empirical maxima of this study, not vendor peaks.
- Quantization decomposition (§4.3, Eq. 1, Table 6): precision ratio = E_cpuFP32/E_cpuINT8; only 3 of 16 above unity: batch_norm 1.27, layer_norm 1.10, attn_value_matmul 1.02; 13 below: softmax 0.04 (~27× INT8 penalty), avg_pool_token_mixer 0.05 (~18×), depthwise_conv2d 0.16 (~6×), gelu 0.20, residual_add 0.28, ffn_gemm 0.57, qkv 0.58, out_proj 0.59, patch_embed 0.52, attn_score 0.73, xcit 0.78, downsample 0.67, group_norm 0.98. Mechanism: CPU EP executes QDQ with explicit DequantizeLinear/QuantizeLinear nodes around operators lacking integer kernels, and CPU INT8 kernels are less mature; Vitis AI folds QDQ into an integer datapath end to end, so the architecture ratio E_cpuINT8/E_npuINT8 includes CPU conversion cost on one side only and is an **upper bound** on NPU architectural advantage (two compiled graphs not captured). Fused attention block check: CPU INT8 fused 0.129 J vs 0.126 J sum of isolated constituents (within 2% recovery); block precision ratio 0.43.
- Softmax inversion (§4.2, Fig. 4): CPU, N=3136: softmax = **1.29% of five attention-core operators' FLOPs, 26.39% of their measured energy**; at N=49 0.06%/2.1%; at N=197 0.22%/2.8%; softmax matched attn_value_matmul's energy (26.39%) while doing ~1/26 of its arithmetic. Avg→large corner: N rose 15.9× (N² = 253×); score matmul energy grew 262×, softmax grew **556×** (excess ~2.1×); iGPU softmax grew 94× vs score matmul 45× (same ~2.1× excess), iGPU softmax 2.3× score matmul energy at large corner. Attributed to streaming the non-cache-resident score matrix (read+write traffic, low arithmetic per element); **no hardware counters captured**, offered as hypothesis. NPU large-corner attention unavailable (silent CPU partition), so not measured on NPU.

Numbers, with conditions (all from this paper unless noted; HX 370, Windows 11, ONNX Runtime 1.30.0, package power via uProf 100 ms, idle-subtracted, N=197 unless stated):

- Idle floors 7.2 W (FP32 session) / 10.9 W (CPU INT8 session); NPU engaged residual +2.3 W package; analytic P×t overstatement 16–62%; break-even idle drift median 38 W.
- CPU vs NPU deployed peaks in this study: 1.1 / 2.5 / 3.1 TFLOP/s achieved (CPU/iGPU/NPU) — not vendor TOPS (Table 1 says up to 50 TOPS INT8 XDNA 2).
- Precision ratios (CPU FP32/CPU INT8, >1 = quantization saves): 13/16 < 1; strongest penalties softmax 0.04, avg_pool 0.05, depthwise 0.16; largest savings batch_norm 1.27, layer_norm 1.10, attn_value 1.02.
- Softmax share of five attention-core operators, CPU: N=49 0.06% FLOPs / 2.1% energy; N=197 0.22% / 2.8%; N=3136 1.29% / 26.39%; score-matrix footprint ~39 MB/head, ~472 MB across 12 heads at N=3136.
- LPDDR5x: 32 GB at 7500 MT/s reported; vendor-rated LPDDR5x-8000 peak 128 GB/s (Table 1); ~10 GB/s effective seen on tiny (<10 GFLOP/s) operators at the cache-resident corner.

Gaps (also answers the brief's six questions):

- **What it measures that xdna-trace does not (Q1):** cross-engine (CPU/iGPU/NPU) per-operator energy and time, arithmetic intensity, precision-vs-architecture decomposition, sequence-length routing shifts, and silent-fallback signatures. xdna-trace observes NPU driver jobs/lanes/requests and NPU-domain energy only; it cannot see CPU/iGPU energy or individual operators inside fused jobs. Per-operator energy is *not* obtainable from trace + sensor ioctl alone (same reason the paper isolates operators: Appendix A notes ~100 ms socket samples cannot be attributed to microsecond operators); it requires isolated microbenchmarks or an operator metadata/model catalog. xdna-trace could, in userspace, check baseline stability and perhaps flag suspected fallbacks, but not produce this catalog.
- **Methodology vs our 250 ms sensor-ioctl polling and return-to-baseline integration (Q2):** paper uses package-level uProf at 100 ms over long steady-state loops (5 s warm + 30 s, 5 windows) with once-per-session idle subtraction, amortized per invocation; our protocol uses driver NPU-domain power/clocks at 250 ms integrated over a single request span with return-to-baseline boundary. Consequences that matter: (a) their explicit finding that once-per-session idle drifts (7.2→10.9 W, +51%) and that an NPU residual +2.3 W persists after engagement directly stresses any baseline choice — our return-to-baseline tail captures real residual energy, but a post-engagement baseline vs pre-engagement baseline can differ; sidecar baseline stability/disclosure is warranted. (b) Analytic P×t overstates net energy 16–62% when idle is included — we do not subtract idle, we integrate span with baseline boundary, so the boundary rule is our analogue of their idle subtraction and should be disclosed alongside energy numbers. (c) 100–250 ms sampling cannot resolve single operators or jobs shorter than the interval; their isolation method and our per-request integration answer different questions. (d) Their energy is package-level (CPU+iGPU+NPU+platform), ours is driver NPU-domain, so absolute values are not comparable.
- **Quantization cost mechanism and Q4_1 floor interaction (Q3):** the 13/16 result is on **fixed CPU hardware** under ONNX Runtime CPU EP QDQ: explicit quantize/dequantize nodes around operators without integer kernels dominate low-arithmetic operators, compounded by immature CPU INT8 kernels. Mechanistically it is a graph-boundary conversion cost, not evidence that 4-bit/8-bit weight storage is energy-worse; NPU folds QDQ end-to-end and dense GEMMs still win at INT8. It does not alter our weights-read-only blob floor premise: Q4_1 shrinks DRAM bytes (4-bit in DDR) and FLM dequantizes on-NPU (per BACKLOG), so the DRAM floor stays a lower bound. It does imply (hypothesis) that per-operator energy on low-arithmetic ops (softmax, norm, elementwise, attention GEMV) can be dominated by conversion/dispatch overhead and that IF FLM's dequant/QDQ-equivalent is not fused into the consumer job, our per-job energy includes conversion cost that the weights-only floor does not model; testable against our R≈1.24 residual but not established here.
- **Softmax 26%/1.3% measurement and decode scaling (Q4):** measured on CPU at N=3136, D=768, 12 heads, FP32, via the isolated-operator idle-subtracted method, as share of the five attention-core operators (not whole model); NPU could not compile those cells and silently fell back to CPU, so there is no NPU softmax number. It is an O(N²) score-matrix streaming effect at large-M prefill-like shapes (472 MB score matrix, cache miss). For our LLM decode (M≈1, per-token attention reads KV cache and applies softmax over O(N) scores per head, not an N×N matrix materialized per token), the 26% figure does **not** transfer to single-token decode; it can matter for long-context prefill and for any runtime that materializes attention matrices on CPU/iGPU, and it warns that long-context NPU attention can silently fall back on the Vitis AI stack.
- **Ecosystem assumptions/gaps (Q5):** assumes Windows 11 + ONNX Runtime 1.30 + DirectML + Vitis AI EP (Ryzen AI 1.8.0) + Quark QDQ + AMD uProf package power; no Linux/amdxdna/IRON path, no per-engine power rail, no driver sensor ioctl, no hardware counters, no NPU clock/power-mode disclosure. Assumes the Vitis AI EP can compile/fuse the operator graph: fused attention block crashes the compiler, long-context quadratic attention exceeds the XDNA 2 tile/buffer envelope and silently partitions to CPU, sra_conv2d silently falls back, iGPU gelu silently partitioned to CPU — no compilation error is raised, so a scheduler needs fallback detection. Assumes quantization accuracy is out of scope (not measured). Assumes isolated fixed-shape cache-resident operators predict co-executed behavior (not tested). Also assumes an NPU residual power state exists and is a cost of engagement (+2.3 W package).
- **DRAM floor constants / clock disclosure (Q6):** no change to our 50 GB/s effective DRAM basis or weights-read-only floor. Paper cites 128 GB/s as vendor LPDDR5x-8000 theoretical peak and ~10 GB/s effective only for tiny low-intensity ops; it explicitly says N=197 is cache-resident and "does not speak to main-memory-bandwidth behavior," and it measures no streaming DRAM bandwidth. Its Table 4 intensity model includes inputs+weights+output with fixed dtype widths, compatible with our floor being a lower bound. It reinforces CAND-3 clock/basis disclosure by *failing* it on the NPU: only "up to 50 TOPS INT8" is given, no NPU clock or power mode, while CPU/iGPU clocks are listed; its achieved 3.1 TFLOP/s NPU roof is explicitly not a vendor peak. Also reinforces disclosing energy baseline (idle drift / NPU residual) and distinguishing package vs device domain.

Feature candidates:

1. **Power-sidecar baseline-stability diagnostic** (xdna-trace `correlate`/`report`, optional): inspect pre/post request quiescent samples in `PREFIX.power.jsonl`, report baseline p10/median and drift, and flag when post-NPU quiescent power is elevated relative to pre-request baseline (grounded in §3.2's +2.3 W NPU residual and 7.2→10.9 W cross-session idle drift). Use case: validate mJ/token and energy-per-job claims; catch captures where return-to-baseline boundary or power baseline shifts bias energy numbers. No new ioctl, sidecar data already exists.
2. **Separate experiment / calibration lane (not a core feature):** reproduce the paper's isolated-operator protocol on the host Linux NPU/CPU for a small operator set (e.g. GEMM, softmax, norm at decode vs prefill shapes) using existing NPU sensor ioctl and CPU power source, to obtain Linux-side per-operator energy and test whether the QDQ conversion-cost and long-context fallback findings transfer to the Linux/amdxdna/FLM stack. Use case: calibrate CAND-2 per-layer floors / add an optional conversion-overhead term, and produce a host-side counterpoint to a Windows/ONNX-only catalog.
3. Otherwise **none for core xdna-trace (knowledge only)** — the paper's per-operator energy oracle is outside driver-trace visibility.

Errata/notes (vs the rank-15 one-liner in FURTHER_READING.md):

- One-liner: "Ryzen AI 9 HX 370 (our SoC family), per-operator CPU/iGPU/NPU energy; quantization a net energy COST for 13/16 operators; softmax 26% of attention energy at long context. Directly relevant to RESULTS.md energy protocol and per-operator floors." Corrections/clarifications:
  - "Per-operator energy" is **package-level, idle-subtracted, amortized throughput energy** from AMD uProf (100 ms) under Windows, over 5×30 s back-to-back loops — not single-shot or single-request energy, and not engine-isolated (NPU residual and other-engine/platform power are in the package domain). It is not directly comparable to our driver sensor-ioctl NPU-domain mJ/token.
  - "Quantization a net energy COST for 13/16 operators" is specifically **CPU INT8 vs CPU FP32 under ONNX Runtime QDQ** (the matched-precision control arm), driven by explicit QuantizeLinear/DequantizeLinear nodes around low-arithmetic operators and less mature CPU INT8 kernels; the NPU Vitis AI path folds QDQ and was not shown to be net-cost. The architecture ratio comparing CPU INT8 to NPU INT8 is an upper bound because CPU conversion cost is counted only on the CPU side; accuracy cost of INT8 was not measured. The abstract's "and for the fused attention block" is supported: CPU INT8 fused block 0.129 J vs 0.126 J sum of isolated parts, block precision ratio 0.43.
  - "Softmax 26% of attention energy at long context" is **26.39% of the five attention-core operators' energy for 1.29% of their FLOPs, on CPU at N=3136 (D=768, 12 heads, FP32)**; NPU cells at that corner silently fell back to CPU and were excluded, so it is not an NPU result and not a whole-model share. At N=197 it is 2.8% energy / 0.22% FLOPs; the effect is an O(N²) score-matrix streaming phenomenon, not a decode (M≈1) result.
  - "Directly relevant to RESULTS.md energy protocol and per-operator floors": overstates directness. The paper is a different OS/runtime/workload (Windows ONNX ViT operators vs our Linux amdxdna/FLM LLM decode), uses package power vs our NPU sensor, and supplies no decode per-token floor. Its transferable lessons are methodological: same-session idle baseline discipline, quantifying residual/engagement power, distrust of arithmetic-only energy models, and silent-fallback hazards — not numeric constants for our floor model.
  - The device is the 12-core HX 370 (4 Zen 5 + 8 Zen 5c), not our Ryzen AI 7 350; table's vendor peak memory is 128 GB/s LPDDR5x-8000 theoretical while installed memory reports 7500 MT/s, and no measured streaming DRAM bandwidth is given.

## [W2-16] Power-Centric Methodology for Edge AI SoC (IPDPS-W '26) — status: read 2026-12-27

Sources read: full 7-page PDF (Politecnico di Milano repository copy, https://re.public.polimi.it/bitstream/11311/1328650/1/mlperfnpu_RAW.pdf, fetched through a reader proxy because direct curl/web_fetch hit a Cloudflare 403; 7 pages, published in 2026 IEEE IPDPSW / RAW, pp. 361–367, doi 10.1109/ipdpsw71298.2026.00052). Authors: Giulio Mantovi, Davide Paltrinieri, Giuseppe Sorrentino, Christian Pilato, Davide Conficconi (DEIB, Politecnico di Milano). Code link in paper: https://github.com/necst/ryzenAI-MLPerf.

Claims: MLPerf Inference's reference toolflow is Linux-centered and does not support the Windows-based Ryzen AI stack, so the authors add a bridging layer + custom SUTs around unmodified LoadGen to run valid MLPerf Inference v5.0 submissions across CPU, iGPU (DirectML), and NPU (Vitis AI) execution providers under one ONNX Runtime frontend. Because fine-grained/backend-specific power telemetry is unavailable (especially for the NPU), they estimate accelerator power by subtracting CPU package power from SoC socket power (AMD µProf only), then subtract an idle baseline, and evaluate power/energy both at total-socket and incremental-accelerator domains. On ResNet-50 v1.5 INT8 image classification, the NPU wins throughput and system-level samples/J in every configuration; under a tighter Server p99 latency target (100→50 ms) CPU+iGPU throughput collapses while CPU+NPU stays relatively stable.

Facts — platform, bridging, and power method (§III, §IV):

- Platform (§IV, §II): "AMD Ryzen AI 300 series SoC (Strix Point)", XDNA2 NPU (eight columns, each four compute tiles + one memory tile; Fig. 1), 12-core CPU (two clusters, 16 MB + 8 MB L3), RDNA 3.5 iGPU with 16 CUs. Windows-based stack; Ryzen AI SW v1.6.1 + ONNX Runtime (CPUExecutionProvider / DmlExecutionProvider / VitisAIExecutionProvider), AMD Quark Quantizer, `amdnpu` driver; AMD µProf 5.2.431.0. Not our Ryzen AI 7 350 SKU, not Linux/amdxdna/FLM.
- Workload (§IV-A): **ResNet-50 v1.5 quantized to INT8**, ImageNet validation inputs, 224×224 RGB, MLPerf Inference v5.0. Only image classification; no LLM, decode, KV-cache, or per-token measurement. NPU supports only batch size 1 [19]; iGPU batch sizes 1–128 tested, best BS=32 selected; CPU config not stated beyond "CPU". MultiStream not run natively (NPU BS=1 cannot do concurrent multi-sample); derived as 8× SingleStream 99th-pct per MLPerf rules.
- SUTs/bridging (§III-A/B, Figs. 2–5): bridging layer adapts LoadGen ↔ Windows execution; QSL prepares/caches inputs; SUTs cover Offline (serialized max-throughput), SingleStream (one query at a time), Server (FIFO queue + worker, Poisson arrivals). For Server, fixed loads 4/40/100/300 QPS and MLPerf Optimized mode; p99 latency constraint = 100 ms or 50 ms. Reported metrics average 50×1-minute executions, validated against full 10-minute runs.
- Power method (§III-C, §IV-B): **AMD µProf timechart only**, 100 ms sampling (Offline, 5 independent 2-minute runs averaged; no ETW, no driver/ioctl sensor, no external meter). Reads SoC socket power `P_sock` and CPU package power `P_cpu`; defines `P_acc ≜ P_sock − P_cpu` (iGPU+NPU combined). Idle baseline is taken when data is loaded into cache but before inference (per MLPerf Power [21]); incremental target-accelerator power is `ΔP_acc ≜ P_acc − mean(P_acc_idle)`. Assumes only one accelerator is active per experiment so the combined iGPU+NPU residual attributes to the active backend. Idle baseline = **3.2 W**.
- Power domains reported (§IV-B, Figs. 7–9): system-level **samples/J = throughput / total socket power** (Fig. 8), and accelerator-level **samples/J = throughput / incremental NPU power** (Fig. 9). Both reported because "fixed-platform overheads partially offset this advantage"; note the **best mode flips** between the two views (Balanced wins system-level; Powersaver wins incremental).
- NPU operating modes (§III-C, §IV): Powersaver, Balanced, Performance, Turbo, Default (adapts to Windows power mode), configured through Ryzen AI SW/xrt-smi; the EP is unchanged, so mode changes frequency/power limits inside the NPU. Paper gives mode names but no NPU clock frequencies or power limits.
- Latency mechanism (§IV-A, Table I, Fig. 6): CPU+iGPU relies on batching BS=32 for throughput; at the 50 ms p99 target the optimal configuration drops to BS=1, so sustainable QPS falls 55.7 → 20.9 (**−62.5%**). CPU+NPU Default (already batch-1) falls 224.3 → 193.2 QPS (**−13.9%**); Powersaver/Performance/Turbo show similar trend (e.g. Turbo 322.2 → 281.3). CPU-only cannot satisfy the 50 ms target (dash entries). Mechanism is queueing/batch-size service-time headroom, not a power-mode effect.

Numbers, with conditions (all [W2-16]; Ryzen AI 300 Strix Point, Windows, Ryzen AI SW 1.6.1, ONNX Runtime, ResNet-50 v1.5 INT8, ImageNet 224×224, MLPerf Inference v5.0; Offline throughput in samples/s from Table I; power figures from §IV-B/Figs. 7–9):

- Offline throughput: CPU 27.5±1.0; iGPU BS=1 75.8±0.4; iGPU BS=32 158.0±1.0; NPU Default 266.2±1.6; Powersaver 122.7±0.7; Balanced 218.1±1.6; Performance 269.9±1.1; Turbo 334.0±0.8.
- Headline speedups: **12.2×** = Turbo NPU 334.0 / CPU 27.5 (performance-maximizing); **2.1×** = Turbo NPU / iGPU BS=32 158.0. Not against iGPU BS=1 (would be 4.4×).
- SingleStream p90/p99 latency: NPU modes 3.1–9.5 ms p90 / 3.4–10.3 ms p99 (Turbo fastest 3.1/3.4); iGPU BS=1 13.8/14.0 ms; CPU 38.8/42.7 ms. iGPU BS=32 latency not reported ("-").
- Server 100 ms Optimized QPS: CPU 7.3±0.5; iGPU BS=1 55.7±0.7; iGPU BS=32 60.3±2.0; NPU Default 224.3±1.0; Powersaver 99.1±1.8; Balanced 185.3±3.8; Performance 245.3±1.2; Turbo 322.2±2.1. Server 50 ms Optimized QPS: CPU "—"; iGPU BS=1 20.9±1.4; iGPU BS=32 "—"; NPU Default 193.2±2.9; Powersaver 71.0±2.4; Balanced 160.3±2.6; Performance 208.1±2.8; Turbo 281.3±0.7. Drops from 100→50 ms: iGPU BS=1 55.7→20.9 = −62.5%; NPU Default 224.3→193.2 = −13.9%.
- Socket power (Fig. 7, Offline): baseline 3.2 W; CPU 48.3 W; CPU+iGPU 35.5 W and 42.5 W (two batch configs; text says "peak 35.5 W" but 7.6×/5.6 W and 42.5 W label imply BS=32 is 42.5 W — see errata); CPU+NPU 5.6 W (Powersaver) to 12.2 W (Default), 8.6 W (Balanced), 12.0 W (Performance), 16.9 W (Turbo). Paper states Powersaver 5.6 W is a 6.3× socket-power reduction vs CPU+iGPU and 7.6× vs the most efficient iGPU config for a 22% throughput drop (122.7 vs 158.0).
- System-level samples/J (total socket power, Fig. 8): CPU 0.57; CPU+iGPU BS=1 2.13; BS=32 3.72; NPU Default 21.90; Powersaver 22.04; Balanced **25.26**; Performance 22.40; Turbo 19.78. Headline **44.3×** = 25.26/0.57 (Balanced vs CPU); **6.8×** = 25.26/3.72 (Balanced vs CPU+iGPU BS=32).
- Incremental-accelerator samples/J (Fig. 9): Default 32.2; Powersaver **61.9**; Balanced 44.4; Performance 32.9; Turbo 33.4. Powersaver is ~1.4× Balanced and ~1.9× Default on incremental power, while Balanced is best on total socket power — a direct demonstration that fixed platform overhead changes the mode ranking.
- All headline numbers are valid MLPerf v5.0 submissions (per authors), averaged over 50×1-min runs, not single-shot measurements; energy is amortized throughput/power over steady Offline runs, not energy per inference request.

Gaps (answers to the brief's questions):

- **Q1 — telemetry and where power comes from:** No ETW and no driver/ioctl sensor; only AMD µProf 5.2.431.0 at 100 ms. µProf exposes SoC socket and CPU package rails but **no separate iGPU/NPU rails**, hence `P_acc = P_sock − P_cpu` and an idle-baseline subtraction under the assumption that only the tested accelerator is active. This is a coarser, software-only attribution than our Linux `amdxdna` driver sensor ioctl (which directly reports NPU-domain power/clocks at 250 ms, i.e. finer NPU attribution but no CPU/iGPU/package rails). Their "limited telemetry" is specifically missing accelerator rails in a Windows package-level profiler; ours is a narrow but direct NPU-domain sensor without cross-engine package telemetry. Neither offers both domains; cross-engine Linux comparisons would still need package power from another source.
- **Q2 — do the 12.2×/2.1× and 44.3×/6.8× transfer to our LLM decode?** Workload is only ResNet-50 v1.5 INT8 (25.6M params, 8.2 GOPS/image, 224×224) via ONNX Runtime/Ryzen AI SW on Windows; conditions are Offline steady-state max throughput (NPU batch-1; iGPU BS=32). Numbers are throughput ratios / total-socket samples-per-joule, not per-request latency or DRAM-streaming bandwidth. They do **not** transfer numerically to FLM LLM decode on Linux (different model class, runtime, OS, batch/streaming regime, memory behaviour); they transfer only as a qualitative direction (NPU batch-1 is competitive and energy-favourable on dense CNN INT8) and as a reminder that "NPU beats iGPU" depends on iGPU batch size and power mode. No DRAM-bandwidth measurement, no LLM, no per-token data.
- **Q3 — latency-constraint finding (62.5% vs 13.9%):** Mechanism is batch-size/service-time headroom, not a GPU hardware defect: CPU+iGPU's throughput advantage requires BS=32; a 50 ms p99 target (Poisson arrivals, FIFO Server SUT) forces BS=1 and loses 62.5% QPS, while NPU already runs batch-1, so its single-sample latency leaves queueing headroom and it loses only 13.9%. Relevance to interactive LLM serving (Lemonade): analogous only at the principle level — token-by-token decode is inherently batch-1 and tail-latency-sensitive, so batching-dependent throughput collapses under tight p99 targets also apply to interactive serving, and an accelerator designed for batch-1 can be more predictable. **Hypothesis (not measured by this paper):** the finding predicts the qualitative advantage of a low-single-request-latency NPU over batching-dependent backends for our interactive use case; the 62.5/13.9% magnitudes are ResNet-50+MLPerf-quality-of-service specific and should not be cited as LLM numbers.
- **Q4 — attribution choices for our known package-level problem / idle baseline:** They do not solve NPU-vs-iGPU separation from package power; they assume one accelerator active and subtract CPU package power from socket power, leaving other SoC/uncore/memory power inside "accelerator". Idle baseline is a single pre-inference average after cache load (3.2 W), subtracted once per configuration/session; no idle drift or post-inference residual-power check (contrast W2-15's 7.2→10.9 W drift and +2.3 W NPU residual), no per-mode baseline re-collection, no mention of thermal state/warmup/repeat ordering. Their transferable methodological contribution is **reporting both total-socket and incremental-accelerator metrics** (because the optimum mode flips: Balanced vs Powersaver) rather than a single "energy" number; our return-to-baseline absolute integration is the analogue of total-domain accounting, not their baseline-subtracted incremental metric.
- **Q5 — ecosystem gaps exposed:** MLPerf tooling assumes Linux; Ryzen AI Windows integration required a custom bridge/SUTs (not upstream MLPerf). NPU exposes only fixed batch 1, making MultiStream non-native (derived by rule); no fine-grained NPU power telemetry in µProf; no NPU clock/voltage/power-limit disclosure per mode (names only); only one workload (ResNet-50 INT8), one platform (Strix Point), one runtime (Ryzen AI SW 1.6.1/ONNX Runtime), no Linux/amdxdna/IRON/Vitis path; no accuracy/quantization-quality analysis; no per-inference energy distribution; no external-meter validation; no idle-baseline drift check; no per-operator or per-request attribution.
- **Q6 — changes to DRAM-floor constants, energy protocol, or clock disclosure:** **No change** to our 50 GB/s effective DRAM basis, weights-read-only floor, or return-to-baseline energy boundary. Paper measures no streaming DRAM bandwidth, uses a small CNN with cache-resident/tiled dataflow, and reports no memory traffic or clock frequencies. It reinforces CAND-3-style disclosure (report power mode and clock/voltage basis; their mode names have no frequency data) and W2-15's baseline-disclosure concern: a one-shot idle baseline without drift/residual check, plus a system-vs-incremental domain choice that changes the recommended mode, means our energy numbers should explicitly state domain (driver NPU-domain, absolute integration including residual) and baseline stability. Their 3.2 W idle baseline vs W2-15's 7.2/10.9 W package idle on HX 370 is a cross-paper non-comparability flag, not evidence of a different floor.

Feature candidates:

1. **Energy-reporting pair: absolute (integrated) and baseline-subtracted, with baseline-stability disclosure** (extends W2-15 candidate): report the pre-request quiescent baseline p10/median and drift from `PREFIX.power.jsonl`, plus whether reported mJ/token is absolute span integration or net-of-baseline; note that ranking can flip between total and incremental views (Fig. 8 vs Fig. 9). Use case: make our mJ/token claims comparable to package-level studies without changing the return-to-baseline protocol; no new ioctl. (Grounded §III-C, §IV-B, Figs. 8–9.)
2. **Separate experiment / platform note (not core code):** if a Windows Ryzen AI host is available, measure the same fixed workload with AMD µProf (`P_sock−P_cpu` subtraction) and with Linux `amdxdna` sensor ioctl to quantify the domain gap and idle-baseline difference; document the Windows-vs-Linux power-attribution asymmetry (supports CAND-5 capability-probe spirit). Use case: cite/calibrate why driver NPU-domain mJ vs package-subtraction samples/J are not interchangeable. (Grounded §III-C, §IV-B; hypothesis that sensor-vs-µProf values diverge materially.)
3. Otherwise **none for core xdna-trace** — the paper is a Windows/MLPerf/ResNet-50 benchmarking protocol around package-level subtraction; it supplies no per-job trace, no NPU clock, no DRAM measurement, and no LLM decode evidence.

Errata/notes (vs the rank-16 one-liner in FURTHER_READING.md):

- One-liner: "Ryzen AI + MLPerf under telemetry limits; NPU vs CPU/iGPU under latency constraints. Comparable methodology to our benchmark protocol; check their power-attribution choices against ours."
  - **Workload scope:** only ResNet-50 v1.5 INT8 image classification (ImageNet 224×224), not LLM/autoregressive decode. The NPU's batch-1 constraint is explicitly likened to LLM decoding in §III-B, but no LLM was measured.
  - **Platform/OS mismatch:** "Ryzen AI" here is a **Ryzen AI 300-series Strix Point** (XDNA2) on Windows with Ryzen AI SW v1.6.1/ONNX Runtime/µProf 5.2.431.0, not our Ryzen AI 7 350 Linux/amdxdna/FLM stack. Same NPU family, different SKU/toolchain; do not cite its 3.2 W idle or throughput as Ryzen AI 7 350 values.
  - **"Telemetry limits":** not driver sensor ioctl, not ETW, not an external meter. It is **AMD µProf 5.2.431.0 at 100 ms**, reading `P_sock` and `P_cpu` only, with `P_acc = P_sock − P_cpu` and one pre-inference idle baseline subtracted. Their attribution is package-subtraction assuming a single active accelerator; our Linux sensor is direct NPU-domain but lacks package/CPU/iGPU rails. The two are complementary, not the same method.
  - **Headline 44.3×/6.8×:** these are **system-level samples/J using total socket power** at the **Balanced** NPU mode vs CPU (0.57 samples/J) and vs CPU+iGPU BS=32 (3.72 samples/J), not device-rail energy and not the best incremental-accelerator mode (Powersaver 61.9 samples/J on incremental NPU power, Fig. 9). "Energy efficiency improvement" is a throughput/total-socket-power ratio (amortized Offline samples/J), not J/inference, not single-request energy.
  - **Headline 12.2×/2.1×:** throughput at **Turbo** NPU vs CPU and vs iGPU **BS=32** (not BS=1). Offline scenario, ResNet-50 INT8, batch-1 NPU.
  - **Latency finding:** the 62.5% iGPU drop is BS=1 55.7→20.9 QPS vs the 100 ms Optimized **BS=1** baseline; NPU Default 224.3→193.2 = 13.9%. Mechanism is batch-size/service-time at the 50 ms Server p99 constraint (Poisson arrivals, serialized FIFO SUT), not an intrinsic "GPU collapses under load" result; iGPU's best 100 ms config was BS=32 (60.3 QPS) and BS=32 cannot meet the 50 ms target at all.
  - **Internal numeric inconsistency:** text (§IV-B) says CPU+iGPU peak consumption is 35.5 W, while Fig. 7 lists both 35.5 and 42.5 W; the stated 7.6× reduction vs the most efficient iGPU config (42.5/5.6 = 7.59) and the 22% throughput drop (122.7 vs 158.0, BS=32) imply **42.5 W for BS=32** and 35.5 W for BS=1. Treat 35.5 W as BS=1 and 42.5 W as BS=32 (hypothesis pending author confirm); either way, CPU+iGPU power is far above CPU+NPU.
  - **"Comparable methodology to our benchmark protocol":** only at the level of idle-baseline/energy-bookkeeping concerns. The paper is steady-state amortized 2-minute Offline averaging over 5 runs at 100 ms sampling with one baseline; ours is single-request return-to-baseline integration at 250 ms driver-sensor polling. Their baseline is 3.2 W (socket) vs W2-15's 7.2/10.9 W (package, HX 370); baseline definitions are not comparable across papers. Their energy domain choice (total vs incremental) changes which NPU mode is "best", which is the main methodological warning to carry into our energy reporting and RESULTS.md disclosure.

## [W2-17] EnerInfer: Energy-Aware On-Device LLM Inference (arXiv 2606.23001) — status: read 2026-12-28

Sources read: arXiv v2 HTML full text (https://arxiv.org/html/2606.23001v2, 24 Jun 2026; abstract, §§1–8, Tables 1–2, Figs. 1–15, references skimmed for platform identity); v1 abstract checked (https://arxiv.org/abs/2606.23001v1 — identical abstract/claims). No fetch failure. Venue header: ACM SIGOPS Annual Technical Conference (Hong Kong). Authors: TUM + Huawei Hilbert Research Center + SJTU. No code artifact linked.

Claims: on-device LLM decode is memory-bandwidth-bound and commercially deployed NPUs/DDRs default to max frequency under sustained inference load. EnerInfer jointly lowers NPU and memory (DDR) frequency during decode to raise tokens/joule while keeping a minimum tokens/s QoE and a 42 °C shell-temperature limit. Because commercial devices lack component-level power sensing and energy-efficiency rankings across (Mem, NPU) configurations are model-dependent and non-monotonic, it predicts throughput and power for unseen LLMs with disaggregated random forests over six structural hyperparameters, picks the most efficient configuration on the throughput/efficiency Pareto frontier that meets a tokens/s floor, applies online feedback if measured speed falls below it, and switches to an MPC-style thermal mode using a linear shell-temperature predictor. Prefill always runs at max NPU/Mem frequency (TTFT untraded); savings are decode-only and exclude CPU/iGPU/display except in §6.4.

Facts — platforms, hardware, and DVFS mechanics (§5, §6 Platforms):

- **No AMD/XDNA2 hardware anywhere in v1 or v2** (no "Ryzen", "AMD", "XDNA", "Strix" in full text). Phones and laptop are **anonymized** ("H-phone", "M-phone", "laptop"); no SoC/SKU, core, NPU, or memory part is named, and no clock or voltage values (MHz) are tabulated. Dev board = **Orange Pi 5 Pro (RK3588)** via **RKLLM** for the NPU path (§5); §4.6 footnote also validates a GPU backend on its **ARM Mali-G610** using MLC LLM/OpenCL. Phones+laptop run an **in-house Ollama-like serving framework** ("similar to Ollama", §5), not a named production runtime. So the brief's "which laptop?" cannot be resolved from the paper: it is not disclosed as a Ryzen AI machine, and there is no AMD result to be a direct hardware counterpoint.
- **Two independent control knobs (§5)**: (i) NPU frequency is set directly (NPU is "exclusively used for running inference tasks"); per-token hook via the engine callback (e.g., RKLLM `LLMResultCallback`). (ii) Mem/DDR frequency is changed through a custom memory-frequency governor that accepts votes from multiple sources (sysfs, PM-QoS-like), EnerInfer being one voter requesting a minimum memory frequency; conflicts resolve to the max of voters, so it defers to a foreground app requesting more. This is a Linux-style sysfs mechanism, but no upstream amdxdna/XRT/FLM path is exercised and the runtime is in-house.
- **Power measurement vs prediction**: in the lab, phones and laptop use an in-house per-component ADC across a current-limiting resistor (§6 Platforms) — i.e., NPU and Mem power are externally separable there; the board uses a FNIRSI FNB58 meter on total system power minus idle. At runtime, because production devices lack these sensors, power is predicted from model structure + frequencies (combined NPU+Mem, or whole-board where component sensing is absent, §4.3). Energy efficiency is defined as tokens/J over NPU+DDR only (§3). So "lacks component-level power sensing" is about deployed devices, not their lab rig.
- **Energy domain**: NPU+Mem hardware energy during decode (excludes CPU/iGPU/display; whole-device only in §6.4 end-to-end, 4.2–11% total-energy saving, with task duration held fixed by display rate and 10 t/s QoE). Board energy is total-board-minus-idle; phones/laptop are external-meter component sums.

Numbers, with conditions (all from this paper unless noted; Q4=4-bit, Q8=8-bit; speeds in tokens/s; "Default" = NPU and Mem at max frequency; Table 2, Figs. 4–7, 12–15):

- **Table 2 (decode speed and efficiency increase w.r.t. Default at QoE=5 or 10 t/s)**:
  - H-phone L1.3B Q4: Default 33.4 t/s → 5 t/s target: achieved 11.7 t/s, **+65% efficiency**; 10 t/s: 11.7 t/s, +65%. Q1.5B Q4: Default 16.8 → 5 t/s: 5.6 t/s, +62%; 10 t/s: 10.1 t/s, +50%.
  - M-phone L1.3B Q4: Default 28.2 → 5 t/s: 16.7 t/s, +26%; 10 t/s: 16.7 t/s, +26%. Q1.5B Q4: Default 14.8 → 5 t/s: 9.2 t/s, +27%; 10 t/s: 11.0 t/s, +26%.
  - **Laptop** L1.3B FP16: Default 27.5 t/s → 5 t/s: 23.2 t/s, **+12%**; 10 t/s: 23.2 t/s, +12%. Q1.5B FP16: Default 18.5 t/s → 5 t/s: 15.7 t/s, **+10%**; 10 t/s: 15.7 t/s, +10%. (Laptop keeps ~84–85% of peak throughput for its 10–12% efficiency gain; phones trade ~3× speed for 65%.)
  - Board G2B Q8: Default 9.3 → 5 t/s: 8.1 t/s, +11%; 10 t/s: cannot meet even at max frequency ("–").
  - Deadline baseline (minimal config just meeting QoE) is **negative** on the laptop (−12% L1.3B, −16% Q1.5B at 5 t/s, 3%/0% at 10 t/s) and −4% on the board at 5 t/s; i.e., lowest-speed-feasible ≠ most efficient, validating ranking/effort (observation 2 / §6.2).
- **Throughput under frequency scaling**: Fig. 4 (phone, Qwen2-1.5B) maps normalized throughput and efficiency over the (Mem, NPU) grid: max frequency = max throughput; energy-optimal setting gives **+70% efficiency**; a **20% throughput cut gives +40% efficiency**. Fig. 7 (laptop, 300 LLMs, normalized to each model's peak): throughput falls to **0.6–0.9×** at setting M6N0 across models; the throughput reduction ratio varies significantly with the frequency pair. Fig. 6: peak-frequency TPOT is quasi-linear in parameter count, with same-size spread (1B models on laptop **34–62 ms/token**, i.e., ~16–29 t/s), and they attribute decode to memory-bound behavior. No per-configuration MHz or GB/s is given, and no DDR-only sweep is reported (all grids move Mem and NPU levels together).
- **Prediction accuracy** (§4.2–4.3, §6.1): RF over 300 synthetic untrained models (80/20, 5-fold CV); disaggregated peak + scaling models. Throughput MAPE 4.2% (laptop) / 2.3% (phone) / 2.4% (board) vs monolithic 12/8.0/7.8%; power MAPE 1.5% (laptop) / 2.2% (phone) / 1.7% (board); Kendall τ of efficiency ranking 0.95 (H-phone), 0.90 (M-phone), 0.96 (laptop), 0.65 (board). Real-model prediction deviations 6.5% (H-phone), 12% (M-phone), 9.7% (laptop), 5.4% (board).
- **Interference** (Table 1): co-running foreground apps change normalized throughput to 0.89–0.99×, Mem power 1.06–1.32×, NPU power 0.90–1.06×; the governor voting rule defers when the foreground app requests a higher memory frequency.
- **Thermal** (§4.4, §6.3): at peak frequency shell exceeds 42 °C in ~100 s and 45 °C in ~200 s; Mem contributes little heat, NPU is the main driver; 20 s history + predicted NPU power linear regression predicts 1–21 s ahead with MAE 0.16 °C, R²=0.988; back-to-back Qwen2.5-1.5B-Q4 stress: Default 690 tokens in 40 s vs Ener (no thermal) 1784 tokens in 165 s; with QoE-constrained thermal control +27.9% tokens and +32.1% duration; relaxed-QoE mode holds <42 °C for >350 s.
- **QoE definition and rationale** (§2.1, §4.1, §6.4, Fig. 13): QoE = decode tokens/s lower bound (5 or 10 t/s in Table 2; Fig. 13 shades "practical QoE > 5 tokens/s") plus shell temperature. Motivation: users read/listen at 4.8/3.3 tokens/s on average (citing Liu et al. 2024); in the text-polishing example the alternative config cuts NPU+Mem power **44%** while holding **>10 t/s**, giving **+38%** efficiency. §6.4 enforces 10 t/s "to keep up with the display rate". Prefill/TTFT is always at max frequency; the policy is decode-only.
- **Synthetic-to-real generalization** (§4.6): adapting to a new platform requires ~300 generated models × ~5 minutes of profiling per model, automatable within a day; target frequency grid is (Mem level × NPU level), with x=0 the lowest available level.

Gaps (answers to the brief's Q1–Q6):

- **Q1 — DVFS mechanics and DDR bandwidth vs power:** they scale **both** NPU and DDR frequency (NPU directly; DDR via a sysfs voting governor), and report only the aggregate effect on decode throughput and tokens/J. They never report MHz/voltage values, never hold NPU fixed while sweeping DDR (no DDR-only experiment), and never measure memory bandwidth in GB/s. Therefore this paper **cannot tell whether lowering DDR frequency reduces effective bandwidth or only saves power at constant bandwidth**. What it does show is that lowering the (Mem, NPU) configuration cuts throughput (Fig. 7: 0.6–0.9× at M6N0; Fig. 4; laptop Table 2 keeps only ~84–85% of peak at its selected point), which is consistent with BW tracking frequency when decode is memory-bound, but is **confounded** because the grid always moves NPU and Mem levels together and low NPU frequency can also bind on dispatch/overhead. **Hypothesis (not established):** effective DRAM bandwidth in decode scales roughly with DDR clock, so our 50 GB/s floor basis is an operating-point value; quantifying that scaling is the DDR-only sweep the paper leaves undone.
- **Q2 — platforms, XDNA2/AMD, control path:** **No AMD/XDNA2 result; the laptop is unnamed and not stated to be Ryzen AI.** Dev board is Orange Pi 5 Pro (RK3588 NPU via RKLLM; GPU check Mali-G610). Control is via vendor/in-house runtime callbacks for the NPU and a sysfs min-frequency voting governor for memory — Linux-adjacent mechanism but not an upstream amdxdna/XRT/FLM or Linux-NPU frequency path, and no AMD power-mode mapping. Not directly transferable to our host; transferable only as concept (frequency operating point as a QoE-constrained knob).
- **Q3 — throughput/power vs our R_agg ≈ 1.0–1.3 at max clocks:** the paper reports no bandwidth, no blob-bytes/time ratio, and no R-style residual, so it neither supports nor contradicts our numeric R_agg. It **qualitatively supports the memory-bound premise** (decode "heavily memory-bandwidth-bound", §1; decode time breakdown dominated by matmuls, Fig. 2; peak TPOT quasi-linear in parameter count, Fig. 6) and its Default baseline is exactly our operating point (NPU+Mem max under sustained load). If decode is DRAM-bound at max clock, lowering DDR frequency should hurt throughput roughly proportionally; their measurements do show throughput dropping under lower-frequency configurations, but with no DDR-only isolation the proportional claim is untested. Their laptop points trade only 15–16% of tok/s for 10–12% efficiency, i.e., modest clock reductions, whereas phones cut to ~1/3 speed for +65% efficiency.
- **Q4 — QoE-preservation claim:** QoE metric is decode throughput (tokens/s) as a **lower bound**, plus shell temperature ≤42 °C. The tolerance is not a small degradation: the target is set at 5 or 10 t/s while peak is 14.8–33.4 t/s on phones and 18.5–27.5 t/s on the laptop (Table 2), i.e., the target is roughly 27–55% of peak. So "preserves QoE" means **achieved tok/s stays above an intentionally lowered human-consumption threshold** (3.3–4.8 t/s read/listen; 10 t/s display-rate cap), not that tok/s was non-binding. tok/s remains the binding runtime constraint (feedback loop triggers on it), TTFT is protected by running prefill at max frequency, and output is consumed at display/reading rate; it does not rely on prefetch/latency-tolerant batching. For our planning rule, the paper says the "wall" in tok/s can be deliberately relaxed to buy J/token, but the max-clock wall itself is unchanged.
- **Q5 — implications for our disclosure practice and wall wording:** our frame currently hard-discloses the **NPU** clock (p50/p10/p90, FRAME-SPEC) but not memory/DDR frequency. EnerInfer makes the missing variable explicit: the 50 GB/s floor basis is an **operating-point** value (clock/frequency state of both NPU and DDR), so (a) the frame should add DDR/memory frequency (or explicitly disclose "memory clock not sampled" with the same absence-vs-empty discipline as NPU clock) as a CAND-3 extension; (b) the RESULTS "at the wall" claim should be worded per operating point — "at the captured operating point (NPU p50 … MHz, DDR …)" — and a lower-DDR-frequency capture does not refute R_agg ≈ 1 if the floor in ms/token moves with the DDR clock; the claim is that observed decode ≈ blob bytes / effective BW at the captured clock state, and the scalar 50 GB/s belongs with that state. No change to the floor formula or constants from this paper alone.
- **Q6 — ecosystem gaps vs our sensor-ioctl approach:** the paper's premise that commercial devices lack component-level power sensing is what motivates its model-based power predictor; our Linux `amdxdna` driver sensor ioctl is a direct component-domain (NPU) counterexample on our host path — it *complements* EnerInfer rather than contradicting it: on our stack we get measured NPU power/clocks in-band (so no ML power model needed for NPU), while EnerInfer covers phones/laptop/board where such a sensor does not exist and still needs throughput prediction and a control policy. It measures per-component power only with an external ADC in the lab, then predicts at runtime; we measure in-band but have no CPU/iGPU/DDR rails. Gap exposed: its control path assumes per-frequency NPU control and a sysfs memory governor; AMD XDNA2 frequency control is coarse (power modes), and no Linux/DDR-frequency control experiment is shown. Also no component-level energy attribution of the efficiency gain split between NPU-clock and DDR-clock reductions is given (only combined NPU+Mem).

Feature candidates:

1. **Frame memory-clock disclosure** (extends existing NPU clock line; FRAME-SPEC amendment, CAND-3): record DDR/memory frequency (e.g., sysfs `scaling_cur_freq` if present) alongside NPU clock, or explicitly disclose "memory frequency not sampled" with the sidecar-absent vs empty distinction. Use case: pin the 50 GB/s floor basis to an operating point so cross-capture R_agg comparisons carry clock state. Grounded in §5 (sysfs min-freq voting governor) and FRAME-SPEC clock-disclosure rule. No new ioctl if sysfs suffices; verify availability on host first.
2. **Wording-only change to RESULTS/BACKLOG planning rule**: state "at the wall" per captured operating point and attach NPU+DDR clock state to the 50 GB/s basis line (CAND-3/SEP-4 style), noting a lower-DDR operating point moves the floor rather than breaking it. Grounded in Table 2/Fig. 7 and §5. No code.
3. **Separate experiment (not core feature): DDR-frequency sweep on host NPU** — vary memory frequency (if controllable) at fixed NPU clock and measure FLM decode tok/s and time-per-token to test whether effective bandwidth scales with DDR clock and whether R_agg stays ~1 across operating points. This is the experiment the one-liner claimed the paper defines but which the paper does not actually run. Use case: validate/adjust the fixed-BW floor basis and qualify "at the wall" wording. Hypothesis pending host control capability.
4. Otherwise **none for core xdna-trace** — the paper is an on-device DVFS policy/evaluation on non-AMD, largely anonymized hardware with no trace/driver telemetry and no DRAM-bandwidth measurement.

Errata/notes (vs the rank-17 one-liner in FURTHER_READING.md):

- One-liner: "NPU/DDR frequency scaling preserves QoE while saving energy. Counterpoint to 'at the wall': DVFS slack means the BW constant in our floors is operating-point-dependent. Our captures must disclose clock state (frame does) and this paper defines the experiment that quantifies it."
  - **Not an AMD/XDNA2 paper and no laptop SKU disclosed.** Full v1/v2 text contain no AMD/Ryzen/XDNA mention; phones and laptop are anonymized ("H-phone", "M-phone", "laptop"), dev board is Orange Pi 5 Pro (RK3588/RKLLM; Mali-G610 GPU check via MLC LLM). It is a conceptual, not a direct empirical, counterpoint to our host results.
  - **"Preserves QoE" is a lowered tokens/s floor, not zero speed cost.** QoE target is 5 or 10 t/s vs 14.8–33.4 t/s peak on phones/laptop (Table 2); achieved speed at the selected setting can be ~1/3 of peak (H-phone L1.3B 33.4→11.7 t/s for +65% efficiency) or ~84% of peak (laptop 27.5→23.2 t/s for +12%). Prefill runs at max frequency; only decode is scaled.
  - **"This paper defines the experiment that quantifies it" is false as stated.** The paper varies Mem and NPU frequency levels jointly, reports no DDR-only sweep, no memory bandwidth (GB/s), no MHz/voltage table, and no component-split energy attribution between NPU and DDR; it cannot distinguish bandwidth loss from power-only savings when DDR frequency is lowered. The DDR-only experiment remains a candidate for us, not something this paper supplies.
  - **"frame does [disclose clock state]" is only partly true.** FRAME-SPEC's hard clock disclosure covers the NPU clock from the power sidecar; it does not include DDR/memory frequency. Adding DDR clock (or explicit unsampled disclosure) is a new candidate, not current behavior.
  - **Energy domain caveat:** reported efficiency gains are tokens/J over NPU+Mem measured with an external per-component ADC for phones/laptop (whole-board minus idle for the board); end-to-end whole-device saving is only 4.2–11% (§6.4), vs the 65%/12%/24% abstract headlines which are NPU+Mem decode-domain and QoE-conditional (5–10 t/s), not whole-device or same-throughput comparisons.
  - The paper's "commercial devices lack component-level power sensing" is not contradicted by our sensor-ioctl path: ours is a driver telemetry lane on Linux/AMD, theirs is a device-agnostic ML predictor for devices without such a lane; the two are complementary, and our measurement is NPU-domain only (no DDR/CPU/iGPU rails).

## [W2-19] Performance-Energy Characterization of ML Inference (HPEC '25) — status: read 2026-12-27

Sources read: full 7-page PDF (USC FPGA/Parallel Computing Lab author copy, https://drive.google.com/file/d/1waGLUa1mE-3EYZPbKeA4Gbs1tMMLCZEi/view, reached from https://sites.usc.edu/fpga/publications/; published in 2025 IEEE HPEC, pp. 1–7, doi 10.1109/HPEC67600.2025.11196674). Authors: Palash Kohli (BITS Pilani), Rakshith Jayanth, Neelesh Gupta, Haoyang Fan, Viktor Prasanna (USC). No fetch failure; IEEE page itself is paywalled but the author copy is complete. Note: dblp lists CoRR abs/2509.25155 against this title, but arXiv 2509.25155 is a different paper (Gupta et al., HiPC 2025, Context-Driven Performance Modeling) — do not cite that arXiv ID for this paper (dblp mismatch).

Claims: the authors benchmark an AMD Ryzen AI Max+ 395 (Strix Halo-class AI PC: 16 CPU cores, integrated GPU, NPU) on CNNs (ResNet-18/34/50 INT8) and LLMs (Llama 3.2-1B, Llama 3.2-3B, Phi 3.5 Mini 3.8B, INT4 weights / FP16 activations), across CPU, GPU (DirectML), NPU (Vitis AI EP), and a hybrid NPU-GPU split (prefill on NPU, decode on GPU). They report TTFT, TPOT, CNN latency/FPS, power, and Energy-Delay Product (EDP). Headlines: NPU gives up to 5.2× CNN latency speedup over CPU at batch 1; GPU beats NPU on LLM decode by up to 22× in TPOT; NPU wins prefill; hybrid gives up to ~93% lower EDP and ~3.5–4× E2E speedup vs CPU-only.

Facts — platform, software, method:

- **Platform (Table II, §IV)**: AMD Ryzen AI Max+ 395, 16 CPU cores, 64 GB memory, NPU 50 TOPS INT8, "overall peak" 126 TOPS; Table II lists CPU peak 3–5 TFLOPS FP32 and GPU peak 0.56 TFLOPS FP32 (the GPU figure is implausibly low for the integrated RDNA-class GPU on this part; treat as suspected table error). NPU described generically as "based on the XDNA architecture" citing the 2024 XDNA paper; the paper does not say XDNA2, does not name the GPU, and is not our Ryzen AI 7 350.
- **Software stack (§IV-A, Fig. 2)**: AMD Ryzen AI Software + ONNX Runtime + Quark quantization; VitisAI EP for NPU; DirectML for GPU; CPU EP for CPU; Olive for CPU/GPU quant/conversion. No version numbers, no OS statement (Windows is implied by DirectML / Ryzen AI stack), no driver/runtime version, no config flags. Not Linux/amdxdna/FLM.
- **Workloads (§IV-B, Table I)**: CNNs ResNet-18/34/50 INT8 (11.7M/21.8M/25.6M params), batch sizes 1–64 (Fig. 5; Tables show batch 1 and 32). LLMs Llama 3.2-1B, Llama 3.2-3B, Phi 3.5 Mini 3.8B, INT4 weights / FP16 activations, prompt lengths 256–2048, batch sizes 1–64 stated as swept; Table III reports context length 1024 only. Output token count for LLM runs is never stated.
- **Metrics (§IV-B, §V)**: TTFT (ms), TPOT (ms), CNN latency (ms) and FPS, power (W), EDP (Js). **No power-measurement method is given anywhere**: no meter/profiler/rail/ioctl, no sampling interval, no idle baseline, no thermal state, no trials/variance. The reported powers (CPU 105–140 W, GPU 115–150 W, NPU 55–110 W, hybrid 120–130 W) are whole-platform/package-scale magnitudes, not NPU-device-domain figures (our driver sensor reads ~1.9 W decode for gemma3-1b). Power domain is not stated.
- **EDP definition is not given**; no equation. The Table III EDP column is internally consistent with `EDP = Power × (TTFT + 100 × TPOT)²` (checked for all 12 rows within a few %, i.e. it behaves like P·T² with T2 = TTFT + 100·TPOT, a 100-output-token fixed assumption). That is a derivative inference, not stated in the paper. So "EDP" is not a pure energy-delay or per-request metric and is not comparable to our mJ/token.

Numbers, with conditions (all [W2-19]; Ryzen AI Max+ 395, Windows ONNX Runtime/VitisAI/DirectML, no power method/domain disclosed; Table III = context 1024):

- **Table III — Llama 3.2 1B**: TTFT ms CPU 2286.61 / GPU 1201.58 / NPU 661.56 / Hybrid 644.56; TPOT ms 18.99 / 31.69 / 54.51 / 28.11; Power W 115 / 123 / 56 / 130; EDP Js 2057.68 / 2413.86 / 2104.31 / 1556.31.
- **Table III — Llama 3.2 3B**: TTFT ms 5442.61 / 2075.46 / 1273.42 / 1115.75; TPOT ms 46.06 / 33.97 / 125.51 / 16; Power W 106 / 117 / 55 / 120; EDP 10791.66 / 3629.91 / 10535.01 / 887.808.
- **Table III — Phi 3.5 Mini 3.8B**: TTFT ms 6246.32 / 2782.7 / 1396.29 / 1321.89; TPOT ms 60.65 / 13.84 / 246.46 / 17.69; Power W 110 / 130 / 58 / 120; EDP 16696.06 / 2392.533 / 39358.945 / 1153.2.
- **Prefill/decode speedups (text §V-A + Table III)**: NPU TTFT vs CPU 79.5% lower (1B factor 3.46×; 3B 4.27×; Phi 4.47× — abstract "up to 4×"); NPU vs GPU TTFT up to 58% lower (Phi 2782.7/1396.29 = 2.0×; abstract claims 2.2×). GPU decode vs NPU: Table III ratios are 1.7× (1B), 3.7× (3B), 17.8× (Phi at 1024); text's "up to 22×" is not in Table III and must come from a longer prompt length in Fig. 4b (Fig. 4b curves only, no table). "GPU becomes 4.7× faster than CPU" at longest context. Hybrid vs CPU baseline: text quotes 4.9× faster TTFT, 3.7× faster TPOT, 93% lower EDP (conclusion says 4.87× TTFT, 3.7× TPOT, 3.97× EDP; abstract says ~93% EDP reduction and 3.5× E2E).
- **Table IV — CNNs, batch size 1**: ResNet-18 latency ms CPU 7.1095 / GPU 4.6859 / NPU 1.4435; Power W 140 / 150 / 103; EDP 0.00708 / 0.00330 / 0.00021; NPU/CPU 4.93×. ResNet-34: 11.785 / 9.0442 / 2.2668 ms; Power 135 / 140 / 104; EDP 0.01875 / 0.01145 / 0.00053; NPU/CPU 5.20× (the "5.2×" headline), NPU/GPU ~4.0×. ResNet-50: 14.150 / 12.075 / 3.1933 ms; Power 127 / 128 / 103; EDP 0.02543 / 0.01866 / 0.00105; NPU/CPU 4.43×. NPU EDP 35× lower than CPU (ResNet-34) and 21.4× lower than GPU (text typo says "lower EDP than NPU").
- **Table IV — CNNs, batch size 32**: ResNet-18 latency ms 143.279 / 94.789 / 123.073; Power 110 / 115 / 110; EDP 2.2582 / 1.0333 / 1.6840; NPU/CPU 1.16×. ResNet-34: 251.151 / 184.172 / 263.203 ms; Power 112 / 121 / 108; EDP 7.0629 / 4.0142 / 7.4818; NPU/CPU 0.95×. ResNet-50: 282.778 / 200.962 / 297.602 ms; Power 105 / 123 / 110; EDP 8.3962 / 4.0140 / 9.7424; NPU/CPU 0.95×. NPU latency degrades ~93× from BS=1 to BS=32 on ResNet-50, explicitly because "automatic offloading of a majority of the compute graph to the CPU" (§V-B). GPU wins batched (up to 1.4–1.5× over CPU), NPU loses.
- **LLM EDP trends (§V-A, Fig. 4c)**: CPU is lowest EDP for short prompts/small models (Llama 1B CPU up to 66% better); NPU-vs-CPU EDP ratio improves with prompt length, from "3.2× the value of CPU at 256 tokens to 0.72× at 2048 tokens" (wording ambiguous as to which direction; NPU EDP falls relative to CPU as context grows). GPU beats CPU on 3B/Phi with up to 87% lower EDP.

Gaps (answers to the brief's Q1–Q6):

- **Q1 — what it measures that we don't / could we from userspace**: TTFT-vs-TPOT phase metrics and EDP across prompt-length and batch sweeps, plus a hybrid NPU-prefill/GPU-decode configuration comparison and CNN batch-size scaling. None of this is per-job trace data; all are whole-config end-to-end timings and whole-platform power. From Linux userspace we already can derive decode-vs-prefill job windows from the trace (prefill jobs precede Lemonade's request span; decode spans are correlated) and our benchmark harness could add a TTFT/prompt sweep or a hybrid prefill/decode mapping experiment (separate experiment, not xdna-trace), but the paper gives no method or per-phase energy split to adopt (only one whole-config power number per cell, no TTFT vs TPOT energy decomposition despite "performance-energy characterization").
- **Q2 — methodology vs ours (EDP, hybrid config, power attribution)**: **EDP** — paper uses EDP (no formula; de facto P·(TTFT+100·TPOT)², quadratic in latency and fixed-output-token assumption), not mJ/token or J/request. **Refute adopting EDP** as our headline metric: it hides the energy-per-token and fixed-token assumption and neither definition nor output length is disclosed; at most a secondary latency-energy product could be reported with explicit formula. **Hybrid NPU-GPU configuration** — paper's central positive result is splitting prefill→NPU, decode→GPU on Windows ONNX Runtime (NHWC-style graph split, no KV-transfer cost disclosed, and hybrid TPOT for 3B is 16 ms vs GPU-only 33.97 ms without explanation — likely typo or undocumented interaction, flag). On our Linux/FLM stack there is no equivalent prefill-on-NPU/decode-on-iGPU routing path in FLM/Lemonade; our RESULTS already compare CPU/iGPU/NPU planes per task and find iGPU a measured energy negative on decode and competitive on prefill/embeddings, so the qualitative prefill/decode split is consistent with our routing table, but this paper's numbers do not transfer. **Power attribution** — paper simply reports "Power (W)" with no instrument, domain, sampling, or baseline; that is weaker than both W2-15/16 (uProf package/socket subtraction) and our driver sensor ioctl (NPU domain, 250 ms, return-to-baseline). It is **not adoptable**; if anything it is a negative example for our disclosure discipline (our README already flags driver-reported, not metrology-validated).
- **Q3 — specific-claim scrutiny**: "NPU 5.2× over CPU for CNN" = ResNet-34 INT8, batch size 1 (Table IV), also 4.93× ResNet-18 and 4.43× ResNet-50; at batch 32 the NPU loses to CPU (0.95–1.16×) because the runtime offloads most of the batched graph to CPU. Conditions: Max+ 395, Windows, ONNX Runtime/VitisAI EP, INT8, unstated image resolution/dataset, single-run (no trials/error bars). It does not transfer numerically to our host (different SKU/NPU clock/OS/runtime, CNN vs LLM), and our own CNN-class/embedding result already failed the cross-quant equivalence gate — treat 5.2× as a single-batch convolutional throughput ratio only. "GPU 22× over NPU on decode stage" = TPOT comparison, largest model Phi 3.5 3.8B and long context (17.8× at context 1024 in Table III, text says up to 22× in Fig. 4); at 1B it is 1.7×, Llama 3B 3.7×, and GPU is slower than CPU for Llama 1B. Conditions: DirectML GPU lane vs VitisAI EP NPU lane under ONNX Runtime, INT4/FP16, batch 1, Windows; not comparable to FLM + amdxdna. It is a real cautionary data point against assuming the NPU is best for LLM decode on Windows ONNX, but does not refute our Linux/FLM R_agg 1.01–1.27 decode-bound claim: different runtime path (an NPU decode 54–246 ms/token on 1B–3.8B is consistent with a slow/unoptimized Windows attention/decode EP, and the paper gives no memory-traffic/DRAM data to test streaming).
- **Q4 — ecosystem gaps exposed**: Windows ONNX-only stack with opaque EP behavior — the paper itself notes automatic whole-graph offload from NPU to CPU on batching, which is exactly the kind of silent fallback our trace-level attribution exists to expose. No power instrument/domain disclosed, no clock or DVFS state, no idle baseline or residual, no per-job or per-request attribution, no DRAM-bandwidth/roofline measurement, no variance/trials, no runtime/driver versions, missing output-token count and EDP formula, no Linux/amdxdna/FLM/Vitis-IRON path, no accuracy/quantization-quality check. Table II GPU peak (0.56 TFLOPS FP32) is suspect; text has a typo ("21.4× lower EDP than NPU" for GPU) and an unexplained hybrid TPOT discontinuity (Llama 3B hybrid 16 ms vs GPU-only 33.97 ms).
- **Q5 — impact on floor constants / energy protocol / clock disclosure**: **No change** to our 50 GB/s effective-DRAM basis, weights-read floor, return-to-baseline boundary, or frame clock line. The paper measures no DRAM bandwidth, no clocks/frequencies, no per-phase energy, and no defined power domain; its 55–150 W platform-scale powers vs our ~1.9 W driver-sensor decode power are a stark reminder that energy numbers are domain-specific (our README/PROTOCOL already state this). The main carry-over is a disclosure caution (power measurement point/domain must be stated whenever citing cross-paper energy figures), which is already covered by W2-15/16 candidate #1 (absolute vs baseline + domain/baseline disclosure) and W2-17's DDR-clock candidate — no new constant or protocol item from this paper.
- **Q6 — feature candidate**: **none for core xdna-trace — knowledge only** (recorded outcome). The paper offers no measurement or capability our Linux userspace path lacks; its useful role is a counterpoint/reference for Windows ONNX NPU-GPU routing and a cautionary example of undisclosed power-domain/EDP methodology. Any prefill/decode routing or TTFT sweep belongs to the separate benchmark harness, not the tracer, and its hybrid result is already qualitatively reflected in our CPU/iGPU/NPU routing matrix.

Errata/notes (vs the rank-19 one-liner in FURTHER_READING.md):

- One-liner: "Performance-Energy Characterization of ML Inference on Heterogeneous Edge AI Platforms (HPEC 2025) — NPU/GPU prefill vs decode energy split; method reference."
- **"Energy split" overstates it.** There is no per-phase energy split: the paper reports one whole-configuration power (W) per model/config (Table III) and TTFT/TPOT separately; EDP is a single combined product per configuration (formula unstated; Table III values match Power × (TTFT + 100·TPOT)², i.e. assumes 100 output tokens). Power measurement method and domain are entirely unspecified — not a usable "method reference" for power attribution; it is below W2-15/16/17 in method rigor.
- **Hardware/runtime is not our host.** Ryzen AI Max+ 395 (Strix Halo-class, 16-core CPU + integrated GPU + 50 TOPS NPU), Windows-style ONNX Runtime with VitisAI EP/DirectML/CPU EP, not Ryzen AI 7 350 Linux/amdxdna/FLM. NPU is described only as "XDNA architecture" (not XDNA2), clocks not disclosed.
- **"NPU/GPU prefill vs decode"**: true directionally — NPU wins TTFT/prefill, GPU wins TPOT/decode, hybrid maps prefill→NPU + decode→GPU — but the decode ratio is model/context dependent (1.7×–17.8× in Table III; "up to 22×" only from Fig. 4 text at long context), and hybrid TPOT for Llama 3B (16 ms) is anomalously lower than GPU-only (33.97 ms), unexplained.
- **CNN 5.2×** is batch-1 ResNet-34 INT8 latency vs CPU only; at batch 32 NPU drops to 0.95× CPU due to automatic CPU offload. Not a general CNN or LLM speedup.
- **No open gaps for xdna-trace**: paper lacks per-job/request trace, clock disclosure, power-domain disclosure, DRAM measurement, trials/variance, and Linux evidence; our trace and energy protocol already exceed its observability. Record as knowledge-only reference.

## [W2-21] NPU ML Training on Client (arXiv 2504.03083) — status: read 2026-12-28

Sources read: arXiv v1 abstract page (https://arxiv.org/abs/2504.03083) and full HTML (https://arxiv.org/html/2504.03083v1, 10 pages, 8 figures; abridged version to appear in FCCM '25). Authors: André Rösti, Michael Franz (UC Irvine). No fetch failure. No code artifact linked.

Claims: client-side fine-tuning of a 124M-parameter GPT-2 is feasible entirely on the AMD NPU using the open-source IRON/MLIR-AIE bare-metal tool-flow. The authors build a specialized GEMM kernel for a 4×4 partition of AI Engine compute cores and modify `llm.c` (framework-free pure C) to offload 12 GEMM problem sizes during forward and backward passes, leaving all other operations on the CPU. Headline: GEMMs run 2.8×–3.1× faster on the NPU than CPU, yielding end-to-end throughput speedups of 1.7× (mains) and 1.2× (battery) in FLOPS/s and 1.4× in FLOPS/W on battery. They assert this is the first training (not just inference) of a transformer-scale model on a client NPU.

Facts — platform, method, numbers:

- **Hardware is first-generation XDNA (Phoenix), not XDNA2**: Asus Vivobook Pro 15 with Ryzen 9 7940HS, 4×5 AI Engine grid (16 of 20 compute cores used in a 4×4 partition), L1 64 KB/core, L2 memory cores 512 KB, L3 = shared system main memory (§III-A, §VI-A). bf16 inputs, fp32 accumulate/output; ~4 TFLOP/s bf16 theoretical for the 4×4 partition at 1 GHz; int8 advertised 10 TOP/s (§III-A).
- **Software stack**: Ubuntu 22.04 LTS, kernel 6.10, XRT/XDNA driver 2.18.0 (§VII) — out-of-tree XRT, **not** the mainline in-tree `amdxdna` at 6.14. Host runtime is XRT; kernels built via IRON → MLIR-AIE → `.xclbin` + `insts.txt` command-processor instruction stream (§III-C). Framework-free `llm.c`, no PyTorch/TensorFlow.
- **Training scope is GEMM-only offload**: forward and backward GEMMs (12 distinct M×K×N sizes, Fig. 6) run on NPU; softmax, layer norm, optimizer, activation, etc. stay on CPU (§IV, §VII-B). Weights are column-major vs activations row-major, forcing a CPU-side transpose on some calls (§V-B).
- **Minimal reconfiguration**: fixed tile sizes m=64, k=64, n=32 for all variants, so L1/L2 never reconfigure; only shim cores and two runtime parameters change per problem size. Their approach is 3.5× faster than full-array reconfiguration on the first iteration of a new GEMM size (§V, §VI-D, §VII-A).
- **Overheads**: per-invocation input copy + transpose + XRT buffer sync + output copy are a large fraction of total GEMM time (Fig. 7; §VII-A); the CPU→NPU→CPU round trip is named the main limiter in §VIII. End-to-end throughput is only hundreds of GFLOP/s versus the ~4 TFLOP/s theoretical, attributed to CPU-bound remaining operations and per-invocation data round trips (§VIII).
- **Numerics**: bf16-input/fp32-accumulate NPU GEMM vs fp32 CPU baseline; mean relative divergence <0.06% (std 0.03%), max 0.1% at 50304×256×768; validation error after 41 epochs slightly better than CPU (§VII-A).
- **Benchmark protocol**: 41 training epochs individually timed, each 197 GFLOP (§VII); CPU dynamic frequency scaling disabled and non-GUI environment; machine restarted between runs. Power measured by polling `/sys/class/power_supply/BAT0/power_now` every 1/4 s — **whole-system battery draw**, not NPU-domain power. No idle baseline, no residual/decay check, no NPU clock disclosure, no trials/error bars beyond box-plots for high-variance figures and "standard deviation <5%" for the rest (§VII).
- **Numbers with conditions**: GEMM speedups mean 3.1× (forward) / 2.8× (backward), largest 4.2× at 256×50304×768, smallest 1.8× at 256×768×2304 (Fig. 6, §VII-A); end-to-end 1.7× mains / 1.2× battery FLOPS/s, 1.4× FLOPS/W on battery (Fig. 9, §VII-B). All on Ryzen 9 7940HS / Phoenix XDNA1 / XRT 2.18.0 / Ubuntu 22.04 / GPT-2 124M / llm.c; no LLM inference decode, no other model, no XDNA2.

Gaps (answers to the brief's Q1–Q6):

- **Q1 — what it measures that xdna-trace doesn't (and could we, from Linux userspace)**: It measures per-GEMM-size training throughput and a coarse per-stage runtime breakdown (copy/transpose/NPU kernel/input-sync/output-sync, Fig. 7), plus end-to-end training epoch time and whole-system battery FLOPS/W. xdna-trace measures inference decode job latency, per-lane job utilization, submit/device split, mailbox IRQs, NPU-domain energy, and request attribution — it has no training-workload adapter and no per-stage host-copy/transpose breakdown. From Linux userspace we *could* trace a training workload at the same amdxdma tracepoint layer (jobs with hwctx ids and fence timing are runtime-agnostic), so job counts/latency/lane utilization and NPU-domain energy would apply to any XDNA2 training stream if one existed; what we could not recover from tracepoints is the Fig. 7 stage split between CPU copy/transpose and NPU execution, which would require instrumenting the host runtime or correlating CPU-side spans (outside current scope, and there is no production NPU training stack on XDNA2 to trace).
- **Q2 — methodology vs ours / "bare-metal" layer**: Their "bare-metal" is the tile/array level: they generate per-problem-size `.xclbin` configurations of L1 compute cores, L2 memory cores, and L3 shim cores, with explicit DMA/switchbox routing and a preloaded command-processor instruction stream, invoked through XRT shared buffers (§III-C, §V, §VI). This bypasses the kernel/driver job-submission abstraction entirely: no amdxdma hw_context, no tracepoints, no job-level trace. Our tool operates one layer up, on the mainline driver's tracepoint stream (hw_context jobs, fence/submit pairs). They are complementary views, not competing ones: tap-level visibility requires tile-level programming; request/job causality requires the driver trace. Their overhead attribution (Fig. 7) is from instrumented stage timing, not in-band tracing; their power is 4 Hz whole-system battery polling, coarser than our 250 ms driver NPU-domain sensor.
- **Q3 — specific-claim scrutiny / does client-NPU training change the ecosystem-gap narrative**: Achieved on **Phoenix XDNA1** (Ryzen 9 7940HS), not our XDNA2 Ryzen AI 7 350: 2.8×–3.1× mean GEMM speedup, 1.7×/1.2× end-to-end FLOPS/s, 1.4× FLOPS/W on battery, with only GEMM offloaded to NPU while the CPU runs everything else. The narrative is refined, not overturned: the silicon can execute transformer training compute (so "NPU is inference-only" is a *tooling* gap, not a hardware incapability), but training still requires hand-written IRON/MLIR-AIE kernels, fixed-size compile-time variants, and a framework-free C codebase — there is no production training path in Lemonade/FLM or the Ryzen AI production stack, and the prototype stops at hundreds of GFLOP/s due to CPU-NPU round trips. Our ecosystem-gap framing (decode inference tooling barely exists; control/observability tooling does not) stands; this paper adds that the training tooling gap is even larger and remains research-prototype-only, on a previous-generation NPU and out-of-tree XRT.
- **Q4 — ecosystem gaps exposed**: (a) No framework or production-stack training support on the NPU (no PyTorch/ONNX training backend on XDNA; manual IRON kernels + `llm.c` only); (b) no reusable optimizer/backward-pass/softmax/layernorm kernels — everything non-GEMM stays on CPU; (c) reconfiguration and per-invocation buffer copy/sync/transpose costs are unsolved and dominate for small GEMMs; (d) no zero-copy buffer path, no layout-coherent rewrite; (e) no NPU clock/power-domain telemetry, no idle-baseline handling, no per-stage or per-job attribution even in the research setup; (f) dependence on out-of-tree XRT 2.18.0 rather than mainline amdxdma, and on first-gen XDNA; (g) no trace/profiling tooling for NPU training workloads at all — the paper's own stage breakdown is bespoke instrumentation. Each of (a)–(g) is a tooling/ease-of-use gap that would have to close before client training is practical.
- **Q5 — impact on floor constants / energy protocol / clock disclosure**: **No change** to the 50 GB/s effective-DRAM basis, weights-read floor, R_agg bands, return-to-baseline boundary, or frame NPU-clock line. The paper measures no memory bandwidth/DRAM traffic (its GEMM is compute/tile-locality-bound with L2 reuse, a different regime from decode weight streaming), reports no NPU clock or DDR frequency, and its energy method (whole-system battery `power_now` polled at 4 Hz, no idle baseline, no residual check, CPU DVFS disabled) is weaker than our protocol. It is a cautionary example for cross-paper energy comparison (whole-system battery FLOPS/W vs our NPU-domain mJ/token) and reinforces the existing disclosure candidates (state power domain and clock state; CAND-3/W2-17), but adds no new constant or protocol item and does not bear on decode H1/H3 thresholds.
- **Q6 — feature candidate**: **none for core xdna-trace — knowledge only** (recorded outcome). The paper exposes no measurement or capability our Linux userspace path lacks for its actual scope (inference decode causality on XDNA2/FLM), and there is no XDNA2 training stack in the ecosystem to attach a training adapter to; a generic correlate adapter would violate the "second adapter once a second consumer exists" rule since no consumer exists. Knowledge value: (i) confirms the ecosystem training gap is tooling, not silicon; (ii) documents the tile-level bare-metal layer and its overhead profile; (iii) strengthens the disclosure-discipline argument about power-domain comparability. Revisit only if an XDNA2 training runtime (IRON-based or production) actually appears on Linux — then a training-job correlate adapter and a tile-vs-driver observability note would be new candidates.

Provenance/notes:

- One of the original harvest search results (Exa, queries.md second block) that was never picked up; the audit closing that hole. The paper is an FCCM '25 abridged-version submission, 10 pages, no artifact repository linked.
- **Not XDNA2**: Phoenix first-generation XDNA (Ryzen 9 7940HS), 4×4 partition of a 4×5 AI Engine grid, XRT 2.18.0 on Ubuntu 22.04/kernel 6.10. Do not cite its 2.8×/1.7×/1.4× numbers as XDNA2 or Ryzen AI 7 350 values.
- **Training, not inference**: workload is GPT-2 124M fine-tuning via llm.c (forward+backward GEMMs), not autoregressive decode; it does not test or contradict our decode DRAM-bound claim, and its compute-bound GEMM regime should not be conflated with decode weight streaming.
- **"End-to-end on the NPU" is GEMM-only**: only matrix multiplications are offloaded; the remainder stays on CPU, and the conclusion explicitly identifies CPU execution and CPU-NPU data movement as the throughput limiters.
