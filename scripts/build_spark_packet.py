#!/usr/bin/env python3
"""Build the curated Spark/frontier strategist context packet.

Output: docs/SPARK-PACKET.md (regenerable; gitignored).
Sizing rationale: the full repo (traces, runs/, .dat/.json artifacts,
.venv, caches) is excluded. The packet is the code + README + the
evidence docs (RESULTS/PROTOCOL) + git history + VISION, plus two
small mail-agent excerpts (BACKLOG perf section, VISION lane policy)
that ground Goal 2. PUBLIC/SYNTHETIC only: no mail content, no
operator identifiers, no raw traces.

Usage: python3 scripts/build_spark_packet.py [--chars-per-token 4]
"""
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
MAIL_AGENT = ROOT.parent / "mail-agent"
OUT = ROOT / "docs" / "SPARK-PACKET.md"

# (path relative to ROOT, or absolute; section title)
FILES = [
    ("docs/VISION.md", "Vision, goals, and strategist questions"),
    ("README.md", "Tool overview and usage"),
    ("benchmarks/RESULTS.md", "Measured evidence (paired runs, prefill chunking, power)"),
    ("benchmarks/PROTOCOL.md", "Benchmark protocol standard"),
    ("benchmarks/PROTOCOL-COMPARISON.md", "Cross-surface comparison protocol"),
    ("CHANGELOG.md", "Release trajectory"),
    ("src/xdna_trace/cli.py", "CLI entry"),
    ("src/xdna_trace/record.py", "Capture (trace-cmd lifecycle, privilege model)"),
    ("src/xdna_trace/parse.py", "Trace parsing"),
    ("src/xdna_trace/correlate.py", "Job↔request correlation"),
    ("src/xdna_trace/report.py", "Reporting"),
    ("src/xdna_trace/spans.py", "Span model"),
    ("src/xdna_trace/power.py", "Power/energy sidecar integration"),
    ("src/xdna_trace/tracepoints.py", "Tracepoint definitions"),
    ("src/xdna_trace/doctor.py", "Pre-flight checks"),
    ("src/xdna_trace/paths.py", "Path resolution"),
    ("src/xdna_trace/adapters/lemonade_journal.py", "Lemonade journal adapter"),
    ("src/xdna_trace/adapters/sse_workload.py", "SSE workload adapter"),
]


def git_log(n=30):
    try:
        out = subprocess.run(
            ["git", "log", "--oneline", f"-{n}"],
            cwd=ROOT, capture_output=True, text=True, timeout=10,
        )
        return out.stdout.strip()
    except Exception as e:  # noqa: BLE001
        return f"(git log unavailable: {e})"


def _excerpt(path, start_marker, end_marker, label):
    """Slice [start_marker, end_marker) from path. FAIL LOUD if the
    start marker is absent — a silently-shrinking packet is how the
    Ember blind arm came to assert (falsely) that the BACKLOG
    section was missing from the packet."""
    if not path.exists():
        raise SystemExit(f"packet build FAILED: {label} source missing: {path}")
    text = path.read_text()
    start = text.find(start_marker)
    if start == -1:
        raise SystemExit(
            f"packet build FAILED: {label} start marker not found "
            f"in {path}: {start_marker!r} — fix the marker or the "
            f"source doc; refusing to emit a silently truncated packet"
        )
    end = text.find(end_marker, start + len(start_marker)) if end_marker else -1
    section = text[start:end] if end != -1 else text[start:]
    return section.strip()


def mail_agent_excerpts():
    return [
        ("mail-agent BACKLOG (performance section)",
         _excerpt(MAIL_AGENT / "BACKLOG.md",
                  "## Performance / characterization",
                  "## This repo", "mail-agent BACKLOG")),
        ("mail-agent VISION (privacy invariant + lane policy)",
         _excerpt(MAIL_AGENT / "VISION.md",
                  "## Privacy invariant", "## Surfaces",
                  "mail-agent VISION")),
    ]


# Anchors that MUST appear verbatim in the emitted packet. The blind
# test (2026-12-20) showed a worker-tier arm grep-asserting the
# BACKLOG excerpt absent while it sat at packet line 4842 — a
# truncated read the model then reported as verified fact. The
# builder now proves presence at build time so no arm has to take
# the packet's contents on faith (or on a broken grep).
REQUIRED_ANCHORS = (
    "git log --oneline -30:",
    "## mail-agent BACKLOG (performance section)",
    "14.3",            # qwen3.5-4b tok/s from BACKLOG perf section
    "jobs/token",      # 3.03 jobs/token derivation anchor
    "## mail-agent VISION (privacy invariant + lane policy)",
    "never leaves the host",  # VISION lane-policy RAW invariant
)


def verify_packet(text, section_titles):
    """Raise SystemExit if any required section/anchor is missing
    from the packet about to be written."""
    problems = []
    for title in section_titles:
        if f"## {title}" not in text:
            problems.append(f"missing section heading: {title}")
    for anchor in REQUIRED_ANCHORS:
        if anchor not in text:
            problems.append(f"missing required anchor: {anchor!r}")
    if "(git log unavailable" in text:
        problems.append("git log unavailable inside packet")
    if problems:
        for p in problems:
            print(f"packet verify FAILED: {p}", file=sys.stderr)
        raise SystemExit("packet build FAILED: verification (see above); "
                         "packet NOT written")


def main():
    cpt = 4.0
    if "--chars-per-token" in sys.argv:
        i = sys.argv.index("--chars-per-token")
        cpt = float(sys.argv[i + 1])

    sections = []
    total_chars = 0
    for rel, title in FILES:
        p = ROOT / rel
        if not p.exists():
            print(f"WARN missing {rel}", file=sys.stderr)
            continue
        body = p.read_text(errors="replace")
        sections.append((title, rel, body))
        total_chars += len(body)

    for title, body in mail_agent_excerpts():
        sections.append((title, "mail-agent (excerpt)", body))
        total_chars += len(body)

    log = git_log()
    total_chars += len(log)

    lines = [
        "# Spark strategist context packet — xdna-trace (+ mail-agent excerpts)",
        "",
        "PUBLIC/SYNTHETIC ONLY. No mail content, no operator identifiers, "
        "no raw traces. Generated by scripts/build_spark_packet.py.",
        "",
        f"git log --oneline -30:\n```\n{log}\n```",
        "",
    ]
    for title, rel, body in sections:
        lines.append(f"## {title}")
        lines.append(f"<!-- source: {rel} -->")
        lines.append("")
        lines.append(body.rstrip())
        lines.append("")

    packet = "\n".join(lines)
    verify_packet(packet, [t for t, _r, _b in sections])
    OUT.write_text(packet)
    est_tokens = int(total_chars / cpt)
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes, "
          f"~{est_tokens} tokens @ {cpt} chars/token, "
          f"{len(sections)} sections)")
    print(f"est. cost @ $1.25/$4.25 per 1M (4k answer): "
          f"${est_tokens / 1e6 * 1.25 + 4000 / 1e6 * 4.25:.3f}")


if __name__ == "__main__":
    main()
