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
- Output files (including the power sidecar) are opened
  O_NOFOLLOW|O_CREAT|O_EXCL; record refuses to overwrite existing
  artifacts.
- The output directory is chowned back to the invoking user only
  when record created it; a pre-existing directory is left alone
  (-o /etc/x does not hand /etc to anyone).
- `recover` treats its state file as untrusted input: event names
  are validated against the live tracepoint set and enable files
  are written O_NOFOLLOW.
- Three environment variables (XDNA_TRACE_SYSFS_ROOT,
  XDNA_TRACE_LOCK_PATH, XDNA_TRACE_ACCEL_ROOT) are test seams and
  are IGNORED when running as root.
- Concurrent `record` captures are refused via an exclusive lock
  (/run/xdna-trace.lock); state save/restore mutates global tracefs
  state and is restored on exit, including on SIGINT/SIGTERM/
  SIGHUP/SIGQUIT. The lock serializes record against record only:
  it does not guard against `recover` or external tracers (perf,
  bpftrace) mutating tracefs concurrently.
- doctor's Lemonade check opens a TCP connection to a local port
  (default 13305). It is a reachability probe only; under sudo it
  runs as root, so anything listening on that port sees a
  root-originated connect.
- Output files are pre-created O_NOFOLLOW|O_EXCL and the .dat inode
  identity is re-verified immediately before trace-cmd writes it.
  Residual risk: the microseconds between that check and trace-cmd's
  open are a theoretical TOCTOU window; a directory-level swap after
  the dropped workload starts is a second residual (O_NOFOLLOW
  guards the final path component only). Both require the invoking
  user's own account to be adversarial, or sudoers granted narrowly
  (NOPASSWD for this binary); under full-sudo delegation they are
  hardening, not escalation. Output directories writable by
  untrusted users remain a bad idea; record never chowns a
  directory it did not create.
- `trace-cmd` is resolved to an absolute path once per run; before
  that resolution the invoking user's PATH is trusted. sudoers with
  `secure_path` set (the distribution default) closes this.
- Ring-buffer overruns on long captures are detected from
  trace-cmd's lost-event report lines and warned on stderr; counts
  from an overrun capture are lower bounds.
