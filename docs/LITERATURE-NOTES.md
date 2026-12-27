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
