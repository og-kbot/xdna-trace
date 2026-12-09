# Security Policy

## Supported versions

Security fixes land on the latest tagged release.

## Reporting a vulnerability

xdna-trace runs as root and mutates global ftrace state; take that
seriously when judging impact. Email the address on the LICENSE
copyright line, or open a GitHub issue marked security-sensitive if
the risk is low. Please include a reproduction. Do not test against
machines you do not own.

## Known design trade-offs (not vulnerabilities, but read before use)

- `record` runs your workload command with privileges dropped to the
  sudo-invoking user (supplementary groups reset, environment
  scrubbed). The tracer itself is root.
- Output files are opened O_NOFOLLOW|O_CREAT|O_EXCL; record refuses
  to overwrite existing artifacts.
- Concurrent captures are refused via an exclusive lock
  (/run/xdna-trace.lock); state save/restore mutates global tracefs
  state and is restored on exit — including on SIGINT/SIGTERM.
