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
  must be present, ASCII-digit positive integers strictly below
  2**32-1 (no 0 UID or GID, no reserved 0xFFFFFFFF, and strings are
  length-capped before integer conversion so pathological digit counts
  cannot escape as an unexpected error); a partial/malformed sudo
  environment is refused (exit 2) before touching tracefs, creating
  artifacts, or launching the workload, never falling back to running
  the workload or chowning outputs to root. A root-console invocation
  with neither variable set keeps the existing no-drop behavior. The
  workload inherits the invoking process's umask; record never
  overrides the process umask (artifact modes are pinned by fchmod on
  the created file descriptors instead).
- Output files (including the power sidecar) are created relative
  to the output directory fd with O_NOFOLLOW|O_CREAT|O_EXCL; record
  refuses to overwrite existing artifacts. The output directory leaf
  is created with one atomic mkdir: only a successful mkdir counts as
  record-created, while FileExistsError (a pre-existing directory or
  one that appears in a race) is classified as not created and is
  never chowned. The leaf is opened with O_DIRECTORY|O_NOFOLLOW and
  verified against the created inode.
- Ownership of output artifacts is applied via fchown on the open
  file descriptor, never by path. The output directory is chowned
  back to the invoking user only when record created it; a
  pre-existing directory is left alone, and artifacts are chowned
  only when that directory is already owned by the invoking user
  (otherwise they stay root-owned and record prints a note). If a
  final ownership safety-net fchown fails, record leaves the artifact
  in place (root-owned) and prints a warning rather than deleting
  valid evidence; only empty or partial artifacts on actual failure
  cleanup paths (pre-capture abort, failed capture, partial writes) are
  unlinked.
- `recover` treats its state file as untrusted input: it is opened
  O_RDONLY|O_NOFOLLOW|O_NONBLOCK, fstat-checked to be a regular file
  (symlinks, FIFOs, devices refused), capped at 1 MiB, JSON-parsed with
  RecursionError/UnicodeDecodeError handled, and schema-validated
  (events must map string event names to "0"/"1"; subsystem must be
  "0", "1", or "X") before restore. Event names are validated against
  the live tracepoint set and enable files are written O_NOFOLLOW.
- Three environment variables (XDNA_TRACE_SYSFS_ROOT,
  XDNA_TRACE_LOCK_PATH, XDNA_TRACE_ACCEL_ROOT) are test seams: they
  are IGNORED whenever running as root and only honored for non-root
  probing/doctor fixtures. Every privileged entry point (`record`,
  `recover`, and `doctor`) re-applies the hardcoded root defaults at
  runtime, so a non-root import with seams set followed by privilege
  gain (or a library caller invoking a privileged path) cannot carry
  import-time seam paths into root operation; explicit module-attribute
  fixture monkeypatches remain test-only.
- Concurrent `record` captures are refused via an exclusive lock
  (/run/xdna-trace.lock, mode 0600, regular file only — a symlink,
  FIFO, or device at that path is rejected); state save/restore
  mutates global tracefs state and is restored on every exit path
  (success, workload/trace-cmd failure, unexpected OSError caught
  cleanly with no traceback, and SIGINT/SIGTERM/SIGHUP/SIGQUIT).
  The lock serializes record against record only: it does not guard
  against `recover` or external tracers (perf, bpftrace) mutating
  tracefs concurrently.
- Signal contract: handlers are installed before any artifact or state
  file is created, so a SIGINT/SIGTERM/SIGHUP/SIGQUIT during
  pre-capture setup exits 128+signum without leaving a root-owned state
  snapshot behind. The FIRST signal during a capture forwards the
  signal to the active child, stops tracing, extracts the trace buffer
  into the private staging directory, installs the partial .dat into
  the final artifact fd, SKIPS report/parse/JSON export (no .json
  success artifact; an interrupt before report also skips report
  promptly), restores tracepoint state, prints a message naming the
  partial .dat as not a complete export, and exits 128+signum. A
  SECOND signal while unwinding skips extraction too, kills a hung
  active child, still best-effort stops/resets trace-cmd and restores
  state, and exits promptly with the original 128+signum; a second
  signal during the staging-to-final copy aborts the copy cleanly and
  unlinks the partial final artifact (only if the entry still names
  record's inode). SIGTERM/SIGHUP/SIGQUIT follow the same contract.
- doctor's Lemonade check opens a TCP connection to a local port
  (default 13305). It is a reachability probe only; under sudo it
  runs as root, so anything listening on that port sees a
  root-originated connect.
- Output files are pre-created through the retained directory fd with
  O_NOFOLLOW|O_CREAT|O_EXCL; the final .dat fd stays open across the
  capture. trace-cmd extract/report never receive a path inside the
  user-controlled output directory: extract runs into a fresh
  root-owned private staging directory (mode 0700, created under the
  fixed /tmp root-owned sticky parent, removed in a finally); the
  staging parent is checked to be a root-owned sticky directory before
  use and the command refuses cleanly otherwise. The staging file is
  verified to be a regular file, report reads that staging path, and
  the staging .dat bytes are copied into the pre-created final .dat fd.
  The final .dat directory entry is
  re-verified to still point at that fd's inode before extraction and
  before/after the copy; a swap is refused. This closes the earlier
  directory-swap/TOCTOU path-based write window. Output directories
  writable by untrusted users remain a bad idea; record never chowns a
  directory it did not create and never hands artifacts to the user
  inside a root-owned directory.
- `trace-cmd` is resolved from a fixed list of system paths
  (/usr/bin/trace-cmd, /bin/trace-cmd, /usr/sbin/trace-cmd,
  /sbin/trace-cmd), never the caller's PATH (record, recover, and
  doctor share the resolver). The selected path is lstat-checked: a
  final symlink is refused (not followed), and the candidate must be an
  absolute root-owned regular executable that is not group/world
  writable. Its resolved parent directory must also be a root-owned
  directory that is not group/world writable; otherwise the command
  fails cleanly without touching tracefs. Residual: execution is still
  by path after validation rather than exec-by-fd; replacement of the
  binary or its parent between validation and exec would require root
  (or a concurrent privileged package-manager write), and the parent
  directory path validation has the same exec-by-path TOCTOU boundary.
- Ring-buffer overruns on long captures are detected from
  trace-cmd's lost-event report lines and warned on stderr; counts
  from an overrun capture are lower bounds.
- Post-processing inputs (trace/merged/correlated JSON, journal text,
  SSE sidecars, power sidecars) are bounded before parsing: whole-file
  caps are 256 MiB for trace JSON (128 MiB for SSE/power sidecars,
  64 MiB for journal dumps), with per-line caps of 1 MiB for SSE and
  power-sidecar lines and 64 KiB for journal lines; oversized or
  non-regular inputs are refused with a clean error. These non-root
  input readers open by path and follow a symlink to a regular file
  (they are not privileged; fstat rejects non-regular targets). JSON
  input is parsed strictly (NaN/Infinity/-Infinity literals rejected,
  and a parse_float hook rejects non-finite floats produced by
  overflow such as `1e999`) and clock metadata fields (`realtime_ns`,
  `monotonic_ns`, `journal_tz_offset_s`, `drift_ns`) must be finite
  numbers, not bools or numeric strings; deep nesting returns a clean
  error. JSON output is emitted with `allow_nan=False`, and
  ValueError/OverflowError/RecursionError at correlate/report/power/SSE
  and CLI boundaries return a clean error rather than a traceback. The
  recover state file keeps its tighter 1 MiB cap and its O_NOFOLLOW
  open (it refuses symlinks).
