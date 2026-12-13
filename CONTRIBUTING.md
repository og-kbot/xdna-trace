# Contributing

Short version, because this codebase has opinions:

## Setup

    python -m venv .venv && .venv/bin/pip install -e .[dev]
    .venv/bin/pytest          # 173 tests collected, fully offline — no NPU required

Tests run against a checked-in fixture corpus (see
`tests/fixtures/FIXTURE-NOTES.md`). If you are touching parser or
report behavior, the golden anchors in the fixtures are the contract:
if a count changes, either your change is wrong or the anchor needs a
conscious update — never a silent one.

## Ground rules

- **Stdlib-only runtime.** No new runtime dependencies. Dev
  dependencies: pytest, and that's the bar.
- **The root-tool contract matters.** `record` runs as root and
  mutates global tracefs state; changes there need tests for the
  failure paths, not just the happy path. See SECURITY.md for the
  threat model.
- **Never silent.** Parse failures are counted and reported; probes
  fail loudly on missing capability. If your change adds a path that
  swallows an error, expect it to be questioned.
- **No real hardware data in commits.** Fixtures are synthetic
  (2000xx PID space). Do not commit traces captured on your machine.
- Conventional Commits; keep PRs single-purpose.

## Where help is wanted

- A second runtime adapter (the join layer takes generic request
  spans; see `src/xdna_trace/adapters/`) — open an issue first with
  the target runtime's request metadata.
- Kernel-version fixtures: if you run a different kernel and
  `sudo xdna-trace probe` shows unknown tracepoints, an issue with
  the probe output is genuinely useful.
- Docs are never done. POSITIONING.md states the claims the code
  must back up; hold docs to that standard.
