# CAND-1 spec — submit vs device time split (driver-queue vs device)

*Status: implemented (2026-12-27; commit 8ec5454, glm-5.4 review
approved-with-nits, nits fixed in-session same day). Amendment from
review: two stray pair classes the spec originally left uncounted —
sent+fence WITHOUT run (capture opened mid-job) and run WITHOUT sent
in a sent-bearing trace (dropped event) — are now counted and
disclosed (`n_no_run`, `n_run_only`); JSON gains `anomaly_note`
(null when zero). All other review nits fixed (docstring wording,
README example, zero-complete test). Backlog ref:
docs/BACKLOG.md CAND-1 (SHIPPED). Evidence: docs/LITERATURE-
NOTES.md §[7] + docs/HARVEST-DIFF.md §2 (pass-B-only semantics,
adopted); emission facts re-verified against torvalds/linux master
drivers/accel/amdxdna/aie2_ctx.c (file:line cites below are from the
fetched master copy, /tmp/harvest-b/A5_ctx.c, 2026-12-27).*

## Pass-B semantics (baked in, verified against source)

These driver behaviors define what the split is allowed to claim:

1. **`sent to device` is attempted-submit, not acceptance.** It is
   emitted on the unconditional `out:` path of `aie2_sched_job_run`
   (aie2_ctx.c L468), *including* when the firmware post failed
   (`if (ret)` at L453 → fence becomes `ERR_PTR(ret)`, job put, no
   signal ever comes). A submitted job therefore always has run+sent;
   only successful submits acquire a `signaling fence`.
2. **`signaling fence` is handler-entry, not completion instant.** It
   fires in `aie2_sched_notify` (L232) BEFORE `dma_fence_signal(fence)`
   (L237) — the response-handler path, microseconds ahead of the actual
   fence signal. Fine for bracket purposes; must not be described as
   "completion".
3. **`job free` op is lossy** (L480, forced `DEFAULT_IO`; `drv_cmd` may
   already be freed). Command type is not recoverable at free; nothing
   in this split infers anything from free-time op.
4. **No-fence jobs are ambiguous by construction**: run+sent without a
   signaling fence means EITHER failed submit OR capture ended before
   completion (trace truncation). These are indistinguishable from the
   trace and are counted + disclosed, never attributed device time,
   never silently dropped.

## Problem

`report`'s latency line (run→fence per job) conflates two very different
costs: how long the driver took to hand the job to firmware
(run→sent-to-device: host-side submission cost — channel checks, execbuf
construction, mailbox write), and how long the firmware+device took to
finish it (sent-to-device→signaling fence: the entire device-side life
of the job). A slow token today cannot be blamed: "16 ms p50" might be
a driver-queue stall (host problem) or device execution (NPU problem).
The kernel already emits both boundary events; our parser already
captures them into the trace JSON (parse.py stores every xdna_job
instant with its phase label); only `report` arithmetic is missing.

## Design

### Pairing (report.py `job_pairs` extension)

Keep the existing fence-keyed pairing (one definition, never forked).
Each pair dict additionally records `sent_ts` when a `sent to device`
phase exists for the same fence key. Three pair classes result:

- **complete**: run + sent + fence → submit bracket (run→sent) and
  device bracket (sent→fence) both computable; submit + device ≈ the
  existing latency (within phase-emission ordering).
- **no_fence**: run + sent, no fence → counted under `n_no_fence`
  (disclosed ambiguity: failed submit vs truncated capture).
- **anomaly**: fence without sent (should not happen per the source;
  counted under `n_anomaly` if it ever does — disclosed, never hidden).
- **stray classes (review amendment)**: `n_no_run` = sent+fence without
  run (capture opened mid-job — head-side analogue of no_fence) and
  `n_run_only` = run without sent, in a sent-bearing trace (dropped
  event). Both counted and disclosed; neither attributes any time.

### Output contract

Text (new lines after the existing `Latency` line; busy/latency/energy
lines themselves UNCHANGED — the split is additive):

```
Split (complete jobs): submit p50/max 0.012/0.031 ms
                       device p50/p95/max 16.31/17.80/18.32 ms
No-fence jobs:         3  (failed submit or trace truncation — indistinguishable)
```

`--json` adds:

```json
"split": {
  "submit_ms":   {"p50": 0.012, "max": 0.031},
  "device_ms":   {"p50": 16.31, "p95": 17.80, "max": 18.32},
  "n_complete": 857, "n_no_fence": 3, "n_anomaly": 0,
  "n_no_run": 0, "n_run_only": 0, "anomaly_note": null
}
```

Percentiles nearest-rank (shared `spans.nearest_rank`). `n_no_fence > 0`
is a data property, not a warning: disclosed in text and JSON, exit code
unchanged. `n_anomaly > 0` prints the count plus a note ("fence without
sent-to-device — unexpected per driver source; report this trace").

### Definitions (DRY)

New module constant `SPLIT_DEFINITIONS_NOTE`, rendered adjacent to the
split lines and into the JSON `split` object:

```
submit = job run -> sent to device (attempted submit; unconditional
emission incl. error path, aie2_ctx.c L468); device = sent to device ->
signaling fence (handler entry, BEFORE dma_fence_signal, L232/L237);
no-fence jobs = failed submit OR trace truncation (indistinguishable)
```

Rendered from ONE constant by both text and `--json` (same rule as
FRAME-SPEC's DEFINITIONS_NOTE). The frame's definitions line is NOT
extended — the split carries its own note where it appears.

### Scope guards

- `correlate`, `--phases` (E4), energy integration: unchanged. E4's
  pairing consumes `job_pairs()` return; the added `sent_ts` key is
  additive and phases.py ignores unknown keys (verify in DoD).
- Old fixtures/captures whose parser output lacks `sent to device`
  events (e.g. pre-7.x kernels, if any fixture predates it): split
  section omitted entirely, disclosed note "no sent-to-device events in
  trace — split unavailable", exit 0. Never invented.
- Frame (FRAME-SPEC): untouched. CAND-3 (peak-basis line) stays a
  separate amendment.

## Acceptance (DoD)

1. Fixture anchors: submit/device percentiles computed once from the
   seed fixture and recorded in tests/test_report.py + tests/fixtures/
   FIXTURE-NOTES.md, hand-checkable like the existing busy/latency
   anchors.
2. Text and `--json` render from the same summary dict; one
   `SPLIT_DEFINITIONS_NOTE` constant (grep-able, no duplicated strings).
3. No-fence disclosure tested: fixture with a synthetic run+sent-no-
   fence job → count disclosed in both text and JSON, exit 0.
4. Anomaly path tested (synthetic fence-without-sent) → count + note.
5. Old-trace path tested (fixture without sent-to-device events) →
   section omitted + note, exit 0.
6. E4 `--phases` and correlate outputs byte-identical to pre-change on
   the existing fixture corpus (additive `sent_ts` key ignored).
7. README `report` section documents the new lines (test_docs_
   conformance still passes; >100% explanation window intact).
8. No new capture requirements, no new privileges, no record changes.
