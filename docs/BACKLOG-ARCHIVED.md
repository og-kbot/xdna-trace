# BACKLOG — ARCHIVED from npu-campaign 2026-12-29

**Stale as of 2026-12-29.** Kept in the xdna-trace tree for potential
re-harvesting of known open issues (several items remain valid against
the frozen tool). Program-level triage now lives in the campaign SPEC
and research/ watchlist.

# BACKLOG — xdna-trace / NPU program

Single source of truth for open work. Entries are triaged, not
wishes: every item carries an origin (audit finding ID), a
category (BUG = bug bar; PROD = product requirement; HYGIENE =
non-blocking), a priority, and status. Fixed items stay listed
with status=done for the audit trail. Sources: R1 = glm-5.4 red-
team 2026-12-16, R2 = sonnet-5.5 red-team 2026-12-16, AUDIT =
cold architecture audit 2026-12-16. Full evidence: upstream/
xdna-trace-redteam*.md, xdna-trace-audit-20261216.md.

Triage criteria:
- BUG bar: incorrect behavior, security defect, crash on valid
  input, silent data loss/corruption. Priority = worst plausible
  consequence on a stranger's machine.
- PROD: capability or documentation work that changes what the
  tool offers. Priority = user value.
- HYGIENE: cleanup with no behavior change. Priority = whenever
  the touched file is touched anyway.

---

## P1 — fix in the next work session (bug bar)

| ID | Cat | Item | Origin | Status |
|---|---|---|---|---|
| B-01 | BUG | Drift check tests field names, not the print-fmt string JOB_RE parses; a fmt change silently yields zero jobs, rc 0. Read `print fmt:` from the format file and compare (or match JOB_RE against it). | R2-C1 | open |
| B-02 | BUG | `recover` trusts user-owned state file: names now validated + O_NOFOLLOW (fixed R1-S3), but `--force` cannot bypass lock-open errors and the lock is released before restores complete (race: half-restored state). | R2-S5, R2-S12 | open |
| B-03 | BUG | Zero-job-pair trace crashes `report` text mode (p50/irq None formatted); None tok/s crashes correlate formatting; non-dict/None samples crash consumers. Guard + `n/a`. | R2-C3, R2-C4, R1-C3, R2-S10 | open |
| B-04 | BUG | SSE/journal hostile input: non-dict usage/choices raises AttributeError; non-numeric completion_tokens stored; NaN/Infinity exported as invalid JSON; non-UTF-8 trace raises UnicodeDecodeError uncaught. | R2-S10, R2-S11 | open |
| B-05 | BUG | SIGINT before workload spawn: flag set but workload launches anyway and runs to completion. Check flag pre-spawn. | R2-C7 | open |
| B-06 | BUG | SIGINT mid-capture discards the trace entirely (stop/extract skipped); empty .dat + state file persist and block re-run (exit_code==3-only cleanup). | R2-C8, R2-S13 | open |
| B-07 | BUG | Sampler `_loop` catches OSError only; ValueError/IndexError (clock parse) kills the thread silently; error-sample accounting makes n_ok go negative, keeping errors-only sidecars and misreporting counts. | R2-S7, R2-S8 | open |
| B-08 | BUG | `hwctx.<pid>.<n>` owner parse raises ValueError on unexpected shape -> traceback, lost trace; debug_point regex silently drops lines with punctuation in the label, counted as unknown without warning. | R2-C9, R2-C10 | open |

## P2 — scheduled (bug bar, bounded risk)

| ID | Cat | Item | Origin | Status |
|---|---|---|---|---|
| B-09 | BUG | Ring-buffer overrun/lost events undetected (silent head loss). Requires trace-cmd lost-events line detection; needs one real capture to anchor. | R2-C2 | open |
| B-10 | BUG | Energy integration edge loss (up to 2 intervals) + overlap double-count in "total" + upper-median bias; undisclosed in docs. Fix math and disclose. | R2-C6 | open |
| B-11 | BUG | Dir TOCTOU residual: parent-dir swap after workload runs (O_NOFOLLOW protects final component only). Real only under narrow NOPASSWD sudo. Document in SECURITY.md as known limitation; dirfd fix optional. | R2-S1 | open |
| B-12 | BUG | `trace-cmd` PATH re-resolution attack only when sudoers lacks secure_path: keep absolute-path fix, document deployment assumption. | R1-S4, R2-S3 | done (partial: docs pending) |
| B-13 | BUG | correlate `-o` clobbers existing files incl. its own input trace. Refuse input==output. | R2-N15 | open |
| B-14 | BUG | Recover `--force` blocked by lock-open errors (subset of B-02, split for tracking). | R2-S5 | see B-02 |

## P3 — hygiene (batch when convenient)

| ID | Cat | Item | Origin | Status |
|---|---|---|---|---|
| H-01 | HYGIENE | Import cycle record->power->doctor->record; report imports the root-capture stack. | R2-N20 | open |
| H-02 | HYGIENE | Duplicate per-request formatters (report/correlate); duplicated newest-file globs; `dump` wrapper vs inline json.dump; `clock_offset_ns` single-use wrapper. | R2-N10/N19/N2/N4 | open |
| H-03 | HYGIENE | Write-only sidecar fields (header kernel/interval, per-sample clk/t_mono read-back, SSE from_usage consumer-less) — keep or trim after B-10 decides energy math. | R2-N3, R1-N1 | open |
| H-04 | HYGIENE | Impossible-state getattr guards; double out_dir chown call path. | R1-N6 | open |
| H-05 | HYGIENE | `unhandled_known` counter dead by construction (N1 branch) — removed with B-01 fix. | R2-N1 | done (PR #54) |
| H-06 | HYGIENE | env-scrub incomplete (LD_PROFILE, NODE_OPTIONS, BASH_ENV, PERL5LIB) — note: scrub only matters when drop target differs from invoker. | R2-N8 | open |
| H-07 | HYGIENE | Second version gate for TZ refusal (0.3 vs 0.4.1) — unify message/gate. | R2-N12 | open |
| H-08 | HYGIENE | Float ns precision beyond 104 days uptime; 1 ns boundary truncation. Document, do not fix. | R2-C13 | open |
| H-09 | HYGIENE | Quadratic join + deep-copy memory. Only if large-span use materializes. | R2-C14 | open |
| H-10 | HYGIENE | Probe `required` gate may over-refuse on 6.14 if amdxdna_debug_point landed later — verify introducing release. | R2-C16 | open |
| H-11 | HYGIENE | Perfetto lane tid `999000 + i%64` collisions; process_name pid-vs-(pid,tid) ordering; correlate lane rename overwrite. Partially fixed (C8 owner label); remainder open. | R1-C8, R2-C11 | open |

## DOC — documentation truth items

| ID | Cat | Item | Origin | Status |
|---|---|---|---|---|
| D-01 | DOC | recover default-glob claim: help says "./*", code says "./xdna-trace-*"; also `-o demo` state file never auto-found. | R2-D | open |
| D-02 | DOC | doctor "configured port" — host/port hardcoded 127.0.0.1:13305. | R2-D | open |
| D-03 | DOC | power.py docstring promises consumer warning on clock_sample offsets; no consumer reads offset_source. Implement or delete the promise. | R2-D | open |
| D-04 | DOC | SSE docstring still promises chunks/timeline (stale post-purge). | R2-N5 | open |
| D-05 | DOC | doctor._sensor_probe docstring wrong return shape. | R2-N7 | open |
| D-06 | DOC | README "tracepoint fields" doctor claim trivially satisfied (B-01 fixes the check). | R2-D | open |
| D-07 | DOC | SIGINT discards the capture — document. README:108. | R2-D/N17 | open |
| D-08 | DOC | Env seams documented in SECURITY only; README should note they are root-ignored test seams. | R1-S5/R2-N13 | open |
| D-09 | DOC | Root makedirs leaves root-owned intermediate dirs. | R2-N16 | open |
| D-10 | DOC | --sse positional pairing + silent extra-drop. | R2-D | open |
| D-11 | DOC | -o overwrite semantics for correlate. | R2-D | open |

## PROD — product requirements (sprint-planning candidates)

| ID | Cat | Item | Origin | Status |
|---|---|---|---|---|
| P-01 | PROD | Case study: mail-attachment OCR, CPU vs NPU energy (docs/case-study-mail-ocr.md, removed from repo; archived at tasks/final-review/case-study-mail-ocr-ARCHIVED.md). Decide: re-adopt as a documented workload case study (scrub pii-gateway refs), fold into RESULTS.md as a section, or retire. | operator commit 0977fae | open |
| P-02 | PROD | Second real-capture fixture from a different kernel version — strengthens every parse anchor and closes the fixture-shape risk class. | audit | open |
| P-03 | PROD | Second runtime adapter — gated per POSITIONING on a real second consumer appearing; monitor Lemonade ecosystem (WATCHLIST Tier 1). | POSITIONING gate | open |
| P-04 | PROD | FLM upstream posts: #647 (cosine gate FAIL evidence), #759 (serialization evidence). Drafted under the full discipline chain. | sprint plan | open |
| P-05 | PROD | dri-devel doc patch ping (~2026-12-28 if silent). | WATCHLIST | open |
| P-06 | PROD | Whisper-class workload viability re-eval — WO-3 was aborted (RTF ~0.3); re-enter only with a bounded probe-first plan. | WO-3 post-mortem | parked |

## Done (this cycle, for the trail)

| Item | Origin | Status |
|---|---|---|
| Probe phantom feature removed; registry/shims/dead code cut; KNOWN_EVENTS single-sourced; SPEC-web scrubbed | AUDIT | done (PR #47/#48/#49) |
| POSITIONING merged into README; docs purged (2,178 -> 1,928 lines) | AUDIT | done (PR #47) |
| Stamp regenerated + verified programmatically; test count fixed | AUDIT | done (PR #46) |
| P1 sidecar symlink write (root open + chown follow) | R1-S1 | done (PR #53) |
| P1 out-dir chown unconditional | R1-S2 | done (PR #53) |
| P1 recover state-file trust (names/O_NOFOLLOW/dict guard) | R1-S3 | done (PR #53) |
| Clock fields always "" | R1-C1 | done (PR #53) |
| Null-sidecar / zero-pair crashes | R1-C2, R2-C3 (report half) | done/partial |
| 14 tautology/glyph tests cut; 169 remain | triage | done (PR #52) |
