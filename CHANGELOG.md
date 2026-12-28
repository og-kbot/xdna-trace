# Changelog

## 0.11.0 (2026-12-27)

- report: CAND-2 metadata-driven bound classification (spec:
  docs/CAND2-SPEC.md). New pure stdlib-only module
  `src/xdna_trace/bounds.py` (no I/O): YAML-subset metadata parser
  (top-level `key: value` + `- {k: v, ...}` flow-mapping layers, no
  PyYAML), named hard sanity gates (blob-size ratio [0.5,1.5],
  positive-int shapes, dtype_bytes > 0, class set, at least one
  layer), DRAM/compute floors with [2] constants cited, 1-D gap
  clusterer (25% of cluster running range), greedy |log R| matcher,
  table-driven H1/H2/H3/mixed verdict with pre-registered thresholds
  (1.5 / 2.0 / >50% time weight), and tok/s cross-anchor (>2×
  disagreement withholds verdict as "metadata suspect — bound claims
  withheld", exit 0). `report --model-meta FILE [--model-blob-bytes N]`
  adds the `Bound` text section after split and `summary["bound"]`
  JSON (verbatim `model_meta`, constants/sources, thresholds,
  assumption lines); malformed metadata/gate failures exit 1 with the
  gate named; no metadata prints a note only. Optional
  `--fixed-overhead-us` (off by default). README + FIXTURE-NOTES
  updated; 49 new bounds tests + 5 new report tests; 387 total.
  Amendment v1.2 (telemetry-first T_token): `correlate` passes FLM
  usage telemetry through to the correlated request dicts
  (`decode_duration_s` from `decoding_duration`, `prefill_duration_s`
  from `prefill_duration_ttft`, `prompt_tokens`; absent fields stay
  absent, durations validated finite > 0 at the SSE edge). `report`
  / `bounds.analyze_bound` select `T_token` per-capture: telemetry
  (Σ decode_duration_s / Σ completion_tokens, label `telemetry`) when
  every correlated request has telemetry, else de-queued device time /
  completion tokens (label `span-dequeued`) with a note naming the
  downgrade reason, else prior span behavior (label `span-raw`); source
  and value disclosed in text and JSON (`bound.t_token_source`,
  `bound.t_token_ms`). Bands/gates/verdict logic unchanged. 16 new
  tests (telemetry parse/validation, correlate passthrough, bounds and
  report all-present/any-missing/absent branches); 425 total.

- report: CAND-1 submit vs device time split (spec:
  docs/CAND1-SPEC.md). `report.job_pairs()` now records the additive
  `sent_ts` from `sent to device` phases using the same fence-keyed
  pairing (one definition shared with the E4 path; phases.py ignores
  the unknown key); `summarize()` builds a `split` object
  (`submit_ms` p50/max, `device_ms` p50/p95/max, `n_complete`,
  `n_no_fence`, `n_anomaly`, `definitions`) with nearest-rank
  percentiles from `spans.nearest_rank`. Text adds the split lines
  after Latency; both text and `--json` render one shared
  `SPLIT_DEFINITIONS_NOTE` constant. Run+sent no-fence jobs are
  counted and disclosed (failed submit or trace truncation —
  indistinguishable); fence-without-sent anomalies print a count and
  note; old traces with zero sent-to-device events omit the split
  with a disclosed note, exit 0. Frame untouched. E4 `--phases`
  section and correlate outputs verified byte-identical pre/post on
  the fixture corpus. 6 new report tests (fixture anchors + synthetic
  no-fence/anomaly/old-trace/definitions/E4-additive); 331 total,
  fully offline.

- report/record: frame disclosure block (spec:
  docs/FRAME-SPEC.md). `record` writes a `frame` dict into the trace
  JSON — tool/kernel/trace-cmd versions, accel device, PCI id, sysfs
  fw_version (best-effort, null when not exposed; never guessed),
  tracepoints enabled (known + unknown newer-kernel events), power
  sampling interval. `report` renders a `Frame:` section first, in
  text and `--json` from the same dict, plus the NPU clock
  distribution over the window (p10/p50/p90 nearest-rank from the
  sidecar's `npu_clk_mhz` — hard feature: computed strictly, absence
  disclosed with the reason, never silently omitted) and one shared
  DEFINITIONS_NOTE constant ("event-derived, NOT FLOPs-vs-peak").
  No hostname/username (test-asserted). Pre-frame traces disclose
  `frame: null`; no backfill. One extra `trace-cmd --version` probe
  at JSON-write time (invocation contract test updated to 6).
  `load_sidecar` now returns (header, samples, clks); `nearest_rank`
  hoisted to spans.py so latency and clock percentiles share one
  definition. 6 new frame tests; 323 total, fully offline.

- upstream: amdxdna tracepoint documentation patch v4 sent
  2026-12-21 (reply to Sashiko review of v3; corrects job-lifecycle
  execution contexts/ordering). Thread:
  https://lore.kernel.org/dri-devel/sashiko-outbox-273738@kernel.org/
  Shepherding per VISION.md triage: light-touch, one ping
  mid-January 2027 if silent, then close.

- report: E4 `--phases` — per-token job-phase decomposition over an
  existing trace (spec: docs/E4-SPEC.md). New pure module
  `src/xdna_trace/phases.py` (decode_window, cycle_positions,
  firmware_brackets, decompose; stdlib only, no I/O); report's
  fence pairing factored into `job_pairs()` and shared, never forked.
  Section added only when `--phases` given and computable; default
  report output byte-identical (verified against pre-change output
  on the seed fixture). Pre-registered decision thresholds
  unchanged (spec §Decision rule); ambiguous firmware pairing
  (kernel >= 7.3.9 channel-only mbox fmts) counted, `firmware`
  verdict withheld. Open questions Q1–Q3 resolved by fixture
  (90% purity gate; prefill burst excluded below it; op constant
  within decode cycles) and recorded in the spec. 22 `test_phases`
  fixture tests; the real-trace stages of the spec's post-build
  plan subsequently ran on operator captures (stage 2: gemma3-1b +
  qwen3.5-4b, recorded in benchmarks/RESULTS.md).
- phases: stage-5 correction — `decompose` computed `cycle_ms`
  over the whole multi-request wall-clock window, diluting
  `bracket_share_pct` with inter-request idle gaps. Cycle time is
  now the sum of per-request decode spans divided by tokens
  (single-window inputs arithmetically unchanged); regression
  fixture pins that a long idle gap between requests cannot
  collapse the bracket share. Both operator captures re-run:
  qwen bracket share 10.0% -> 12.0%, gemma 14.5% -> 23.4%;
  dominance verdicts unchanged (qwen position-2, gemma uniform).
  Firmware pairing behavior untouched. Companion doc corrections:
  benchmarks/RESULTS.md speed root cause corrected to concurrent
  drive runs queueing on the serialized flm-server (overlap
  47.5-59.1 s/msg vs solo tail 10.6-12.2 s/msg at the same
  585-586 jobs/msg), not prompt length; E4-SPEC status updated to
  implemented with open DoD items listed (blob denominator,
  stage-5 re-review).

## v0.10.0 (2026-12-14)

- upstream: a documentation patch for the amdxdna driver, prepared
  using evidence generated by this tool, is under review on
  dri-devel (submitted 2026-12-12; thread
  https://lore.kernel.org/dri-devel/sashiko-outbox-273738@kernel.org/);
  acceptance pending, stated as review status intentionally.
  Triage 2026-12-21: light-touch shepherding per VISION.md

- docs/ROUTING.md: standalone measured workload-routing table
  (numbers verbatim from RESULTS.md, drift-guard stamp, ledger with
  both repro outcomes) — v0.10 WO-1, fresh-eyes closed after
  finding + fixing a squash-invalidated stamp hash
- harness: per-trial machine-state capture (governor, per-CPU MHz,
  k10temp Tctl) in cpu/igpu/embed baselines, 12 offline tests —
  v0.10 WO-2 part A
- pre-registered governor-pinned contrast (Amendment v0.10.0):
  1.6% median delta < 10% threshold — governor hypothesis
  UNSUPPORTED, WO-3 embeddings attribution stays OPEN; both
  numbers recorded (erratum in RESULTS.md)

## v0.9.1 (2026-12-13, folded into v0.10.0 release)

- embeddings column (Amendment v0.9.1): CPU 33.6 J/doc; iGPU 12.7
  J/doc, ~3x docs/s (prefill-bound work is where the iGPU pays);
  NPU 0.655 J/doc with cross-quant equivalence gate FAIL recorded
  (cosine 0.9746 < 0.99, magnitude incommensurable); FLM batch
  serialization confirmed (+34% docs/s batch-1 -> 8)
- iGPU summarization column (WO-1, PR #21): honest negative — 95.3
  J/task, ~5% faster than CPU, ~56% more package energy on the
  shared plane
- results matrix + reproducibility ledger (PR #26); ledger window
  wording fix (PR #27)

## v0.8.1 (2026-12-13, folded into v0.10.0 release)

- protocol-compliant CPU comparison rerun (warmup trial 0
  implemented and exercised): CPU median 61.1 J/task -> NPU
  advantage 8.0x per task at the frozen boundary (12.2x request
  boundary). SUPERSEDES the 9.6x/14.7x figures as the citable
  headline; both runs remain recorded in RESULTS.md
- v0.8.0 scope-and-grade audit (deepseek-v4-pro, cross-model):
  A PASS, B PASS-WITH-FINDINGS, C PASS-WITH-FINDINGS — warmup gap
  closed in code, plane framing added to CHANGELOG, bring-up
  attempts enumerated, headline stress-tested (survives without
  the outlier: 66.9 -> 61.1 J/task across both fixes)

## v0.8.0 (2026-12-12)

- PROTOCOL-COMPARISON.md: pre-registered CPU-vs-NPU comparison
  protocol (feasibility spike first: intel_rapl binds on AMD Zen —
  package-0 energy_uj exists; battery discharge rejected; ±10%
  precision target; asymmetric measurement planes stated on every
  figure). Amendments from review: pinned quant (Q4_K_M + hash +
  llama.cpp version + flags), 10% output-token equivalence gate as
  pass criteria, named background-load control
- first measured comparison: CPU 73.3 J/task (llama.cpp 1.1.1-1
  CPU-only, gemma-3-1b-it Q4_K_M) vs NPU 5.0/7.6 J/task (boundaries
  a/b) — **NPU 9.6x less energy per task at the frozen boundary,
  14.7x at the request boundary, ~1.8x faster** (planes asymmetric:
  CPU = RAPL package-0 incl. SoC/RAM, NPU = amdxdna driver excl.
  CPU orchestration); equivalence gate passed (2.8-4.3% token-sum
  delta). Four invalid bring-up attempts documented in RESULTS.md,
  never recorded as results
- busy% gate: FAIL, honest negative — column utilization unpopulated
  on 17f0 (0.0% peak at batch 1/4/8 while power tracks load in the
  same reads); busy% stays out of the overlay. Incidental finding:
  flm-server serializes concurrent requests (wall scales linearly)
  — fleet formula needs no batch correction
- cpu_baseline.py: RAPL sampler with wrap-aware deltas, single
  continuous sampler per trial; 6 unit tests on the wrap logic
  (CI caught the import-time sysfs read)
- protocol amendments from review: 1 warmup trial pre-registered
  (discarded before measurement, always); no post-hoc trial
  rejection; frozen-boundary figure leads all headline claims

## v0.7.0 (2026-12-12)

- benchmark harness v2: benchmarks/bench_matrix.py (library client —
  record.main/correlate.main, public helpers only), five-number
  matrix per PROTOCOL.md with mandatory median ± IQR
- PROTOCOL.md: five-number spec; energy boundary FROZEN on
  return-to-baseline by the pre-stated rule (pass-1 data: >= 12.5%
  in every cell, threshold 5%); batch semantics for the boundary;
  threshold floor for gated-idle devices; TTFT source = journal
  telemetry (include_usage)
- first matrix pass: 18/18 ok — 4B model costs 2.4x the energy/token
  of the 1B at LOWER decode power (time-at-load, not peak power);
  TTFT is model-bound, not workload-bound
- fresh-eyes demo validation (docs-only agent, scenario A "summarize
  transcripts"): 0xP0, 5xP1 fixed — energy pipeline documented,
  journal error names the cause, 0-jobs-with-tok/s warning,
  batch-boundary amendment, threshold floor. Evidence pack produced
  and re-run against the fixed tool (npu-campaign
  tasks/demo-fresh-eyes/EVIDENCE-PACK.md): ~5.0 kJ/transcript
  (request-level) / 7.6 kJ (frozen boundary), CPU term a labeled
  placeholder

## v0.6.0 (2026-12-10)

- power/clock overlay (spike-gated at v0.5.0, design in
  tasks/overlay/DESIGN-draft.md): in-record PowerSampler (250 ms,
  ioctl-bracketed timestamps), PREFIX.power.jsonl sidecar carrying
  the final clock dict verbatim; report gains derived
  energy_per_job figures, correlate gains energy_mj /
  energy_per_token_mj. Absent sidecar = warn, never refuse;
  <2 samples per window = omitted, never invented
- first live overlay capture: 18/18 samples, power consistent with
  the spike; per-job energy correctly omitted at 250 ms grid
  (7.25 ms job windows) — request-level integration only, per
  RESULTS.md
- benchmarks/PROTOCOL.md: five-number matrix spec, energy-boundary
  freeze rule pre-stated, busy% gate criteria, bench promotion
  criteria
- note: the overlay's commits were squash-merged inside PR #1
  (8bf0026, titled after the ci fix); the CHANGELOG and tag message
  are the authoritative record, not that commit title

## v0.5.0 (2026-12-10)

- spike gate 1(b/c) PASSED (benchmarks/sensor_spike.py, criteria
  pre-stated): idle 273 mW -> decode 1980 mW (7.2x, outside noise),
  return-to-idle +18.7%, RAPL directional check green. Power/clock
  overlay greenlit; first-cut ~55 mJ/token at 36 tok/s (caveated:
  single run, non-streaming)

- doctor: new pre-flight subcommand — kernel/tracefs/tracepoints/
  accel/trace-cmd/lock as blocking checks, sensors (ioctl probe) and
  Lemonade reachability as warn-level; --json mirrors text; rc 2 only
  on real failures. Privilege-aware: unprivileged runs report
  needs-sudo checks as warns and verdict "partial", never fail a
  healthy machine. First live run also SPIKE GATE 1(a): the amdxdna
  GET_INFO sensor ioctl works from Python (power mW + NPU/H clocks) —
  the power/clock overlay's existence gate is passed
- doctor closes fresh-eyes W4 (the report's last unresolved item):
  FINDINGS §5 asked for an injectable sysfs hook; doctor's
  XDNA_TRACE_SYSFS_ROOT env roots deliver it, making the
  unknown-tracepoints path fixture-testable for the first time
- README: typical flow now starts at doctor (fresh-eyes F-08's
  workflow finding); bug reports should include
  `sudo xdna-trace doctor --json` output
- doctor closes fresh-eyes W4: injectable roots
  (XDNA_TRACE_SYSFS_ROOT/_ACCEL_ROOT/_LOCK_PATH, shared with
  record/probe) make the unknown-tracepoints path fixture-testable

## v0.4.1 (2026-12-10)

Fresh-eyes E2E findings triaged to ship-blockers (tasks/fresh-eyes/FINDINGS.md):

- correlate: REFUSE (rc 1) when the trace lacks journal-TZ metadata
  (journal_tz_offset_s/journal_tz_name, recorded < 0.4.1) or when the
  running timezone's offset AT THE RECORDED INSTANT differs from the
  recording host's — a DST-safe comparison (same zone, different
  season, passes). A mismatch previously joined nothing and exited 0
  — a plausible-looking, silently wrong attribution (F-01)
- BREAKING: traces recorded with xdna-trace < 0.4.1 are permanently
  uncorrelatable (missing TZ metadata -> rc 1, no workaround).
  Consistent with the refuse-don't-guess policy and the 0.3 clock-
  metadata precedent; re-record any trace you still need to correlate
- record: embed journal_tz_offset_s AND journal_tz_name in the trace
  clock metadata
- record/recover: trace-cmd missing on PATH exits 2 with a one-line
  error, checked before any state is touched — recover previously
  dumped a FileNotFoundError traceback (F-02)
- record: --duration 0 or negative refused (rc 2) before any ftrace
  state is touched (F-04)
- correlate: empty journal now warns loudly instead of a silent
  "successful" correlation with zero requests (F-05)
- recover/report: default "newest artifact" selection unified on
  newest-mtime with name tie-break (paths.newest) — recover previously
  used lexicographic order and could restore the wrong capture's state
  (F-06)
- recover: refuses while a capture lock is held unless --force (F-07)
- record: pre-run stderr disclosure of the global ftrace side effects
  (tracepoint subsystem enable + trace-cmd reset) (F-08)

## v0.4.0 (2026-12-08)

Security hardening release (pre-publication):

- record: refuse to overwrite existing output artifacts; output
  writes are O_NOFOLLOW|O_CREAT|O_EXCL (symlink-attack safe)
- record: complete privilege drop — supplementary groups reset via
  initgroups (setgroups([]) fallback), workload environment scrubbed
  (LD_*, PYTHON*, SUDO_*), HOME/USER/LOGNAME set to the target
  account, umask 022
- record: single-writer flock (/run/xdna-trace.lock) — concurrent
  captures refused instead of corrupting each other's tracepoint
  save/restore
- probe: hard-fail only when parser-required tracepoints are missing;
  unknown tracepoints warn and are captured (kernel-evolution tolerant)
- trace_marker calibration path honors the injectable SYSFS_ROOT
- correlate: entry schema guard (traceback-free rejection of
  non-xdna-trace JSON); narrow clock-exception type. Known
  limitation, deferred to v0.4.1: no size bound on input JSON and
  event entries are trusted beyond the top-level shape
- fixtures/examples scrubbed of operator PIDs
- README: corrected test count, privacy section, single-host framing
  for overhead numbers

## v0.3.3

- record: self-calibrating clock — capture bracketed by trace_marker
  events carrying wall/mono pairs; parse computes ftrace-vs-wall
  offset and drift per capture (fixes silent ~2 s wall-clock joins on
  long-uptime boots where [local] trace_clock drifts from
  CLOCK_MONOTONIC)

## v0.3.2

- span semantics documented (decode-only coverage; report/correlate
  p50 divergence explained)

## v0.3.1 and earlier

See git history.

