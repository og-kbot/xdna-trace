# Harvest diff — pass A vs pass B

Comparison of the two independent extractions over the same 14 references
(pass A: docs/LITERATURE-NOTES.md, builder/deepseek-v4.1-flash, anchored
to FURTHER_READING pointers; pass B: docs/LITERATURE-NOTES-B.md,
ember-builder/muse-ember-1.1, fully blinded). Purpose: facts both passes
found are high-confidence; single-pass facts get verified before use;
contradictions are where hidden errata surface. Dated 2026-12-27.

## 1. Agreements — high-confidence facts

- **Tracepoint inventory identical**: 6 events, same field lists, same
  print formats. Both passes enumerate all four `xdna_job` phases and
  locate them in aie2_ctx.c (`sched_notify` ~L232, `sched_job_run`
  ~L404/~L468, `sched_job_free` ~L480).
- **The job interior is model-only, unanimously**: no OS-visible counter
  exposes DMA issue, L1/L2/DRAM occupancy, VLIW fill, or ERT stalls.
  Both passes independently derive the same tool consequence: attribution
  of the sent→fence interior requires shape/dtype metadata + analytical
  models, never direct observation. (Pass B adds: the only firmware-
  internal datum userspace ever gets is post-mortem — DPU PC in timeout
  health reports.)
- **Clock/power is polling, not tracing**: both flag that GET_INFO
  sensors are untimestamped snapshots; cadence is the poller's choice.
- **Peak bases are non-commensurable across papers**: 1.65 vs 1.8 GHz
  XDNA2 assumptions, dtype-dependent peaks (48.36–59 TOPS class); both
  passes conclude %-of-peak figures must restate clock+dtype. Directly
  validates CAND-3.
- **B8's "AMD drivers provide no power info" contradicts A6's sensor
  ABI** — both passes flag it independently and both hypothesize a
  stack/version difference (out-of-tree xdna-driver vs B8's stack).
- **A2's 16-tile XDNA config**: both flagged. Complementary resolutions:
  pass A resolved it (usable 4×4 grid; last column lacks a ShimTile, per
  [2] §4.2.1); pass B flagged it unresolved. Net: resolved, high
  confidence.
- **CAND-2 converges**: both passes independently propose shape/dtype-
  metadata roofline classification as the top tool candidate. Independent
  convergence on the same feature from different families is the
  strongest signal in this harvest.

## 2. Pass-B-only findings — verified, adopted

1. **`sent to device` is emitted UNCONDITIONALLY — including on submit
   error** (aie2_ctx.c `sched_job_run` `out:` path; B verified the
   `if (ret)` fall-through). Pass A missed this. **Impact: CAND-1 spec
   must treat sent→fence as spanning from *attempted* submit; a failed
   submit has no fence and no device time.** Parser-hardening: do not
   treat "sent to device" as proof of device acceptance.
2. **`signaling fence` fires at handler entry, BEFORE
   `dma_fence_signal()`** — microseconds early, not the completion
   instant. Minor but belongs in CAND-1's definitions.
3. **`job free` loses `op`** (forced `DEFAULT_IO`; `drv_cmd` may be
   freed) — internal-command jobs are indistinguishable at free time.
   Reinforces "op is not a compute-op identifier."
4. **Per-job fixed-overhead intercept** (new candidate, CAND-5 below):
   B derived it twice independently — A1's ~3 µs/tile calibrated
   overhead term, and B8's small-job crossover (launch+transfer+mailbox
   dominating tiny jobs). Use case: distinguish "NPU is slow" from "the
   path to the NPU is slow."
5. **Firmware telemetry header carries a fw-context → driver-context
   map** (A6) — the join key if firmware telemetry is ever harvested.
   Logged for the parked firmware-trace candidates.
6. **Epistemic caveat**: B1/B5 (arXiv 2609.*/2607.*) are future-dated v1
   preprints, not peer-reviewed — cited nowhere without that label.

## 3. Contradictions — resolved or flagged

- 16-tile question: resolved (see §1).
- B8 power gap: unresolved as a *fact* (per-machine stack behavior); the
  settle is empirical — a `doctor` capability probe on the host NPU.
  Folded into CAND-5's territory rather than a new spec.
- A4 concurrency caps (6/16 contexts) and L2 sizes: pass B cross-checked
  A1's per-column 512 KB against the kernel doc's totals (consistent);
  no contradictions found on numbers both passes quoted with conditions
  (38.05 TOPS, 17.86-vs-48.36 collapse, 95%/90% abstract claims).

## 4. Candidates surfacing from the diff

### CAND-5 — Per-job fixed-overhead intercept in report
- Source: pass B only (A1 §4 overhead term; B8 §5 crossover; both).
- Use case: separate per-job device time from a fixed host/mailbox/
  setup cost — "the NPU is slow" vs "the path to the NPU is slow";
  also audits A1's ~3 µs/tile calibration against our captures.
- Verdict: candidate — spec AFTER CAND-1 (it needs the sent→fence
  bracket and possibly CAND-1's split as inputs).

## 5. Impact on the backlog

- CAND-1: spec must include the pass-B semantics (attempted-submit
  caveat; signaling-fence-is-handler-entry). Unchanged verdict SPEC-NOW.
- CAND-2: confidence raised (independent convergence). Verdict unchanged.
- CAND-3: confidence raised (both passes hit non-commensurable bases).
- SEP-2: unchanged. SEP-1: unchanged (B adds nothing on trace-unit
  mechanics beyond pass A; [2] remains the reference).
- New: CAND-5 (above). Doctor capability-probe idea noted inside it.
