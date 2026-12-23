# Security Policy

## Supported versions

Security fixes land on the latest tagged release.

## Reporting a vulnerability

xdna-trace runs as root and mutates global ftrace state. Keep that
in mind when judging impact.

Use GitHub's private vulnerability reporting
(Repository -> Security -> Report a vulnerability on
github.com/og-kbot/xdna-trace) instead of a public issue. Do not
test against machines you do not own. Include a reproduction.

## Known design trade-offs (not vulnerabilities, but read before use)

- `record` runs your workload command with privileges dropped to the
  sudo-invoking user (supplementary groups reset, environment
  scrubbed). The tracer itself is root. The drop is fail-closed: when
  running as root, if either `SUDO_UID` or `SUDO_GID` is present both
  must be present, non-negative in-range integers and `SUDO_UID` must
  not be 0; a partial/malformed sudo environment is refused (exit 2)
  before touching tracefs or launching the workload, never falling back
  to running the workload or chowning outputs to root. A root-console
  invocation with neither variable set keeps the existing no-drop
  behavior. The workload inherits the invoking process's umask; record
  never overrides the process umask (artifact modes are pinned by
  fchmod on the created file descriptors instead).
- Output files (including the power sidecar) are created relative
  to the output directory fd with O_NOFOLLOW|O_CREAT|O_EXCL; record
  refuses to overwrite existing artifacts.
- Ownership of output artifacts is applied via fchown on the open
  file descriptor, never by path. The output directory is chowned
  back to the invoking user only when record created it; a
  pre-existing directory is left alone, and artifacts are chowned
  only when that directory is already owned by the invoking user
  (otherwise they stay root-owned and record prints a note).
- `recover` treats its state file as untrusted input: it is opened
  O_RDONLY|O_NOFOLLOW|O_NONBLOCK, fstat-checked to be a regular file
  (symlinks, FIFOs, devices refused), capped at 1 MiB, JSON-parsed with
  RecursionError/UnicodeDecodeError handled, and schema-validated
  (events must map string event names to "0"/"1"; subsystem must be
  "0", "1", or "X") before restore. Event names are validated against
  the live tracepoint set and enable files are written O_NOFOLLOW.
- Three environment variables (XDNA_TRACE_SYSFS_ROOT,
  XDNA_TRACE_LOCK_PATH, XDNA_TRACE_ACCEL_ROOT) are test seams: they
  are IGNORED when running as root and only honored for non-root
  probing/doctor fixtures.
- Concurrent `record` captures are refused via an exclusive lock
  (/run/xdna-trace.lock, mode 0600, regular file only — a symlink,
  FIFO, or device at that path is rejected); state save/restore
  mutates global tracefs state and is restored on every exit path
  (success, workload/trace-cmd failure, unexpected OSError caught
  cleanly with no traceback, and SIGINT/SIGTERM/SIGHUP/SIGQUIT).
  The lock serializes record against record only: it does not guard
  against `recover` or external tracers (perf, bpftrace) mutating
  tracefs concurrently.
- Signal contract: the FIRST SIGINT/SIGTERM/SIGHUP/SIGQUIT during a
  capture forwards the signal to the active child, stops tracing,
  extracts the trace buffer into the private staging directory,
  installs the partial .dat into the final artifact fd, SKIPS
  report/parse/JSON export (no .json success artifact), restores
  tracepoint state, prints a message naming the partial .dat as not a
  complete export, and exits 128+signum. A SECOND signal while
  unwinding skips extraction too, kills a hung active child, still
  best-effort stops/resets trace-cmd and restores state, and exits
  promptly with the original 128+signum. SIGTERM/SIGHUP/SIGQUIT follow
  the same contract.
- doctor's Lemonade check opens a TCP connection to a local port
  (default 13305). It is a reachability probe only; under sudo it
  runs as root, so anything listening on that port sees a
  root-originated connect.
- Output files are pre-created through the retained directory fd with
  O_NOFOLLOW|O_CREAT|O_EXCL; the final .dat fd stays open across the
  capture. trace-cmd extract/report never receive a path inside the
  user-controlled output directory: extract runs into a fresh
  root-owned private staging directory (mode 0700, created under the
  fixed /tmp root-owned sticky parent, removed in a finally), the
  staging file is verified to be a regular file, report reads that
  staging path, and the staging .dat bytes are copied into the
  pre-created final .dat fd. The final .dat directory entry is
  re-verified to still point at that fd's inode before extraction and
  before/after the copy; a swap is refused. This closes the earlier
  directory-swap/TOCTOU path-based write window. Output directories
  writable by untrusted users remain a bad idea; record never chowns a
  directory it did not create and never hands artifacts to the user
  inside a root-owned directory.
- `trace-cmd` is resolved from a fixed list of system paths
  (/usr/bin/trace-cmd, /bin/trace-cmd, /usr/sbin/trace-cmd,
  /sbin/trace-cmd), never the caller's PATH (record, recover, and
  doctor share the resolver). The selected path must be an absolute
  root-owned regular executable that is not group/world writable;
  otherwise the command fails cleanly without touching tracefs.
  Residual: execution is still by path after validation rather than
  exec-by-fd; the candidate directories (/usr/bin, /bin, /usr/sbin,
  /sbin) are root-owned and not user-writable, so an unprivileged user
  cannot swap the binary between validation and exec. Replacement
  would require root or a concurrent privileged package-manager write.
- Ring-buffer overruns on long captures are detected from
  trace-cmd's lost-event report lines and warned on stderr; counts
  from an overrun capture are lower bounds.
- Post-processing inputs (trace/merged/correlated JSON, journal text,
  SSE sidecars, power sidecars) are bounded before parsing: whole-file
  caps are 256 MiB for trace JSON (128 MiB for SSE/power sidecars,
  64 MiB for journal dumps), with per-line caps of 1 MiB for SSE and
  power-sidecar lines and 64 KiB for journal lines; oversized or
  non-regular inputs are refused with a clean error. JSON input is
  parsed strictly (NaN/Infinity/-Infinity literals rejected) and clock
  metadata fields (`realtime_ns`, `monotonic_ns`, `journal_tz_offset_s`,
  `drift_ns`) must be finite numbers, not bools or numeric strings.
  JSON output is emitted with `allow_nan=False`; malformed input
  returns a clean error rather than a traceback. The recover state
  file keeps its tighter 1 MiB cap.
