# Changelog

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
