# Security Policy

## Supported versions

Security fixes land on the latest tagged release.

## Reporting a vulnerability

xdna-trace runs as root and mutates global ftrace state; take that
seriously when judging impact.

Please use GitHub's **private vulnerability reporting**
(Repository -> Security -> Report a vulnerability on
github.com/og-kbot/xdna-trace) rather than a public issue. Do not
test against machines you do not own. Include a reproduction.

## Known design trade-offs (not vulnerabilities, but read before use)

## Known design trade-offs (not vulnerabilities, but read before use)

- `record` runs your workload command with privileges dropped to the
  sudo-invoking user (supplementary groups reset, environment
  scrubbed). The tracer itself is root.
- Output files are opened O_NOFOLLOW|O_CREAT|O_EXCL; record refuses
  to overwrite existing artifacts.
- Concurrent `record` captures are refused via an exclusive lock
  (/run/xdna-trace.lock); state save/restore mutates global tracefs
  state and is restored on exit — including on SIGINT/SIGTERM. The
  lock serializes record against record only: it does not guard
  against `recover` or external tracers (perf, bpftrace) mutating
  tracefs concurrently.
- Output files are pre-created O_NOFOLLOW|O_EXCL and the .dat inode
  identity is re-verified immediately before trace-cmd writes it.
  Residual risk: the microseconds between that check and trace-cmd's
  open are a theoretical TOCTOU window — do not point -o at
  directories writable by untrusted users.
