# Frame spec — disclosure of measurement assumptions in `report`

*Status: implemented (2026-12-21). Deviation from draft: `device_name`
(marketing string) replaced by `pci_id` read from sysfs — an honest
fact the platform actually exposes, not a guess; the NPU clock line is
a HARD feature per operator decision: computed strictly from the
sidecar, its absence disclosed with the reason, never silently
omitted (test-asserted both ways). Origin: FURTHER_READING.md
synthesis, item 1 —
adopt the benchmark-literature disclosure discipline (AIEHalide PACT '26
protocol; SC26 VLIW poster's "peak without the memory story is marketing")
for the reports xdna-trace already produces. Goal mapping: **Goal 3**
(durable tool capability) and **Goal 1** (upstream evidence that answers
maintainers' questions before they ask).*

## Problem

`report` today prints numbers without their frame:

```
NPU busy:           161.3%  (job run->signaling-fence pairs / window; aggregate, lanes below)
  lane hwctx.200001.15: 68.8%  (254 jobs)
```

68.8% of *what*? The definition is partially in the parenthetical, but the
capture conditions are nowhere: what kernel/driver/firmware produced it,
what clock the NPU ran at during the window, what the trace window was,
whether events were dropped, which tracepoints were enabled. A maintainer
reading this in a dri-devel issue six months from now must ask each of
those questions; the data to answer most of them is already captured or
one ioctl away — it is just not *stated*.

Principle (matches E4's ethos, restated for reporting): **disclose, never
hide, never invent.** A frame field the capture cannot provide is printed
as absent, with the reason — not omitted silently, not fabricated.

## Design

Two parts. Part A (record-side): write a `frame` block into the trace JSON
at capture time — the fixed facts of the capture. Part B (report-side):
render the frame plus capture-derived statistics in text and `--json`,
from the same dict (no text/JSON drift).

### Part A: `record` writes `frame` (v1 schema)

`record` adds a top-level `"frame"` key to `PREFIX.json`, sibling of the
existing `"clock"` key:

```json
{
  "frame_version": 1,
  "tool_version": "0.8.x",            // xdna-trace.__version__
  "kernel": "6.14.5-arch1-1",         // os.uname().release
  "trace_cmd": "3.4.0",               // reuse doctor's _trace_cmd_version
  "accel_device": "/dev/accel/accel0",
  "pci_id": "0x1022:0x17f0",          // sysfs vendor+device, honest fact
  "fw_version": "1.0.0.x",            // sysfs fw_version; null if not exposed
  "tracepoints_enabled": ["amdxdna:xdna_job", "amdxdna:..."],
  "power_sampling": {"interval_ms": 250, "present": true}
}
```

Field rules:

- **Tracepoints** come verbatim from the enable-state snapshot the tool
  already writes (`PREFIX.tracepoint-state.txt` source) — the enabled
  set, not the full available set.
- **`pci_id` / `fw_version`** are sysfs reads (bounded); null when the
  kernel exposes nothing. No marketing names — a PCI id is a fact, a
  string like "Ryzen AI 7 350" is an inference.
- **No hostname, no username.** The privacy section of the README already
  flags identifiers; the frame adds only platform facts needed to
  interpret a utilization number. (CPU model is published in every
  benchmark doc in this repo; it stays.)
- **Old traces** (no `frame` key): consumers disclose
  `"frame": null`. Upgrade-on-capture only; no backfill, ever.

### Part B: `report` renders the frame

New `Frame:` section, first in the text output (before the busy lines),
so every number below it is read inside the frame. JSON gets a
`"frame"` object with the same content — both rendered from one
summary-dict entry.

```
Frame:              tool 0.8.x | kernel 6.14.5 | trace-cmd 3.4.0
                    device /dev/accel/accel0 (Ryzen AI 7 350), fw n/a
                    tracepoints: amdxdna:xdna_job +1 more
                    clock offset: trace_marker, drift 446 ms
                    NPU clk over window: p10/p50/p90 1200/1250/1300 MHz
                      (281 sidecar samples @ 250 ms)
                    Definitions: busy = sum(job run→fence) / window
                      (aggregate, lanes overlap); per-lane = interval-union
                      per hwctx (≤100%); latency = per-job; percentiles
                      nearest-rank. Event-derived, NOT FLOPs-vs-peak.
```

Rules per line:

- **Clock disclosure is HARD** (operator decision 2026-12-21): when
  the sidecar yields clock samples, p10/p50/p90 nearest-rank over the
  `npu_clk_mhz` grid, sample count included; the strictness matches
  the hostile-input posture (non-numeric clock values fail the
  sidecar load, same as power_mw). Absence is disclosed WITH the
  reason — `no power sidecar for this capture — clock not sampled`
  vs `power sidecar present but yielded no NPU clock samples` — and
  both paths are fixture-tested. Exit code stays 0 either way: the
  capture is valid evidence, the disclosure is the point.
- **Drift** comes from the existing `clock` dict (`drift_ns`), labeled
  with its `offset_source`. This is load-bearing for correlate joins;
  surfacing it in report costs nothing and catches mis-joined traces.
- **Definitions** are one fixed string, defined once as a module
  constant next to `BUSY_WINDOW_NOTE` and used by both text and JSON
  renderers (DRY — the note and the number cannot drift apart).
  The "event-derived, NOT FLOPs-vs-peak" clause is deliberate: trace
  events carry durations, not MAC counts — a %-of-peak figure is not
  computable from trace data, period. (Erratum, 2026-12-27: an earlier
  draft justified the refusal via "XDNA2 grid config is not public";
  the AIEHalide PACT '26 paper §5.1 publishes the grid — 4×8 = 32
  tiles, 512 int8 MACs/cycle — and computes peaks from it, so that
  rationale was wrong. The missing-FLOPs reason above is the real
  one. Also corrected: the paper runs 16 of 20 XDNA cores — 4×4 of
  the 4×5 array, one shim tile unavailable — not "16 of 32".)
- **E4 / correlate sections** keep their own disclosures (already
  implemented); the frame is the shared header, not a replacement.

### Non-goals

- No metrology claims: power figures stay "single-host,
  driver-reported" per README; the frame does not change that wording.
- No cross-trace comparison logic, no normalization of busy% by clock.
  Disclosure only; interpretation stays with the reader.
- No new capture lane, no hardware trace unit work (FURTHER_READING
  item 2, explicitly deferred).

## Acceptance

1. Fresh capture on the NPU host → `report` prints the full frame;
   `--json` contains the same facts under "frame". ✅ (test_frame_capture_rendered_verbatim)
2. Fixture traces without a `frame` key (existing corpus) →
   "frame": null, disclosed line, exit 0. ✅ (test_frame_absent_old_trace_disclosed)
3. Clock stats strict + tested; sidecar absent vs empty-clock sidecar
   disclose DIFFERENT reasons, exit 0 both ways. ✅ (test_frame_clock_scattered_values,
   test_frame_clock_absence_disclosed_with_reason)
4. Text and `--json` render from the same dict — one definition
   constant, no duplicated strings (grep-able). ✅ (test_frame_definitions_shared_constant)
5. Fixture with `frame` v1 incl. known-null fields — parser tolerant
   of nulls. ✅ (render "n/a" path)
6. No hostname/username anywhere in the frame (test asserts absence).
   ✅ (test_frame_no_hostname_no_username)

Implementation map: record.build_capture_frame() → trace["frame"];
report.build_frame()/fmt_frame()/DEFINITIONS_NOTE;
power.load_sidecar() third return element + power.clock_stats();
spans.nearest_rank() (shared percentile definition). Tests:
tests/test_report.py frame section; invocation contract updated in
tests/test_record.py (6 trace-cmd invocations).
