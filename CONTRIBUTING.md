# Contributing

Short version:

## Setup

    python -m venv .venv && .venv/bin/pip install -e .[dev]
    .venv/bin/pytest          # 173 tests collected, fully offline — no NPU required

Tests run against a checked-in fixture corpus (see
`tests/fixtures/FIXTURE-NOTES.md`). If you are touching parser or
report behavior, the golden anchors in the fixtures are the contract:
if a count changes, either your change is wrong or the anchor needs an
update, and the update must be explicit.

## Ground rules

- Stdlib-only runtime. No new runtime dependencies. Dev
  dependencies: pytest only.
- Root-tool contract. `record` runs as root and
  mutates global tracefs state. Changes there need tests for the
  failure paths as well as the happy path. See SECURITY.md for the
  threat model.
- No silent failures. Parse failures are counted and reported. Probes
  fail loudly on missing capability. A change that adds a path that
  swallows an error will be questioned.
- No real hardware data in commits. Fixtures are synthetic
  (2000xx PID space). Do not commit traces captured on your machine.
- Conventional Commits; keep PRs single-purpose.

## Where help is wanted

- A second runtime adapter (the join layer takes generic request
  spans; see `src/xdna_trace/adapters/`). Open an issue first with
  the target runtime's request metadata.
- Kernel-version fixtures: if you run a different kernel and
  `sudo xdna-trace probe` shows unknown tracepoints, an issue with
  the probe output is useful.
- Docs. POSITIONING.md states the claims the code
  must back up. Hold docs to that standard.
