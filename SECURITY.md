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
  scrubbed). The tracer itself is root.
- Output files (including the power sidecar) are created relative
  to the output directory fd with O_NOFOLLOW|O_CREAT|O_EXCL; record
  refuses to overwrite existing artifacts.
- Ownership of output artifacts is applied via fchown on the open
  file descriptor, never by path. The output directory is chowned
  back to the invoking user only when record created it; a
  pre-existing directory is left alone, and artifacts are chowned
  only when that directory is already owned by the invoking user
  (otherwise they stay root-owned and record prints a note).
- `recover` treats its state file as untrusted input: event names
  are validated against the live tracepoint set and enable files
  are written O_NOFOLLOW.
- Three environment variables (XDNA_TRACE_SYSFS_ROOT,
  XDNA_TRACE_LOCK_PATH, XDNA_TRACE_ACCEL_ROOT) are test seams: they
  are IGNORED when running as root and only honored for non-root
  probing/doctor fixtures.
- Concurrent `record` captures are refused via an exclusive lock
  (/run/xdna-trace.lock, mode 0600, regular file only — a symlink,
  FIFO, or device at that path is rejected); state save/restore
  mutates global tracefs state and is restored on exit, including on
  SIGINT/SIGTERM/SIGHUP/SIGQUIT. The lock serializes record against
  record only: it does not guard against `recover` or external
  tracers (perf, bpftrace) mutating tracefs concurrently.
- doctor's Lemonade check opens a TCP connection to a local port
  (default 13305). It is a reachability probe only; under sudo it
  runs as root, so anything listening on that port sees a
  root-originated connect.
- Output files are pre-created through the directory fd
  O_NOFOLLOW|O_CREAT|O_EXCL and the .dat inode identity is
  re-verified immediately before trace-cmd writes it. Residual risk:
  trace-cmd still opens the .dat by path, so the microseconds
  between that check and trace-cmd's open are a theoretical TOCTOU
  window. The output directory path itself is also opened once
  before capture; a directory-level swap after the dropped workload
  starts remains a residual for path-based consumers such as
  trace-cmd (artifact creation itself stays on the directory fd).
  Both require the invoking user's own account to be adversarial, or
  sudoers granted narrowly (NOPASSWD for this binary); under
  full-sudo delegation they are hardening, not escalation. Output
  directories writable by untrusted users remain a bad idea; record
  never chowns a directory it did not create and never hands
  artifacts to the user inside a root-owned directory.
- `trace-cmd` is resolved to an absolute path once per run; before
  that resolution the invoking user's PATH is trusted. sudoers with
  `secure_path` set (the distribution default) closes this.
- Ring-buffer overruns on long captures are detected from
  trace-cmd's lost-event report lines and warned on stderr; counts
  from an overrun capture are lower bounds.
