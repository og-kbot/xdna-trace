"""xdna-trace — capture and analyze amdxdna NPU kernel tracepoints.

Usage:
  xdna-trace record [--duration S | -- CMD...] [-o PREFIX]
  xdna-trace report [TRACE.json] [--json] [--correlated M.json]
  xdna-trace correlate TRACE.json --journal F [--sse F ...]
  xdna-trace probe
  xdna-trace recover [STATE] [--reset]

See README.md; SPEC A.1/A.2 for the feature set and non-goals
(no TUI, no streaming stat, no eBPF, no HTTP proxy correlation).
"""
import argparse
import sys

from . import __version__
from . import report as report_mod


def _epilog(parser, text):
    parser.formatter_class = argparse.RawDescriptionHelpFormatter
    parser.epilog = text


def build_parser():
    p = argparse.ArgumentParser(
        prog="xdna-trace",
        description="Capture and analyze amdxdna NPU kernel tracepoints",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="typical flow: doctor -> record -> report -> correlate\n"
              "(doctor is step zero: run it first, it says what's missing\n"
              "and how to fix it; probe gives tracepoint detail)\n"
              "run each command with --help for examples",
    )
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command")

    rec = sub.add_parser(
        "record", help="enable amdxdna tracepoints and capture a trace"
    )
    _epilog(
        rec,
        "requires root: run under sudo (tracefs is root-only on most "
        "distros; the workload itself runs with privileges dropped to "
        "your user)\n"
        "examples:\n"
        "  sudo xdna-trace record --duration 10\n"
        "  sudo xdna-trace record -o demo --duration 5\n"
        "  sudo xdna-trace record -o demo -- my-workload --arg\n"
        "outputs: PREFIX.json (trace), PREFIX.dat (raw), "
        "PREFIX.tracepoint-state.txt (restore point)",
    )
    rec.add_argument(
        "--duration",
        type=float,
        default=None,
        metavar="S",
        help="capture for S seconds (default) instead of a child command",
    )
    rec.add_argument(
        "-o",
        "--output",
        dest="prefix",
        default=None,
        metavar="PREFIX",
        help="output prefix (default ./xdna-trace-YYYYmmdd-HHMMSS)",
    )
    rec.add_argument(
        "cmd",
        nargs=argparse.REMAINDER,
        help="workload command after '--' (otherwise --duration sleep)",
    )

    rep = sub.add_parser("report", help="summarize a trace JSON export")
    _epilog(
        rep,
        "examples:\n"
        "  xdna-trace report                 # newest ./xdna-trace-*.json\n"
        "  xdna-trace report demo.json --json\n"
        "MERGED.json is a correlate output (default: TRACE-stem"
        ".correlated.json) — run 'xdna-trace correlate --help' first",
    )
    rep.add_argument(
        "trace",
        nargs="?",
        default=None,
        help="trace JSON (default: newest ./xdna-trace-*.json)",
    )
    rep.add_argument(
        "--json", action="store_true", help="emit the summary as JSON"
    )
    rep.add_argument(
        "--correlated",
        default=None,
        metavar="MERGED.json",
        help="per-request sections from a correlate output",
    )

    cor = sub.add_parser(
        "correlate",
        help="join request spans (journal/SSE) onto a trace",
    )
    _epilog(
        cor,
        "journal contract: lines matching 'POST /api|Streaming completed' "
        "from the lemond user journal, i.e.\n"
        "  journalctl --user -u lemond --since '5 minutes ago' --no-pager\n"
        "    | grep -E 'POST /api|Streaming completed' > journal.txt\n"
        "--sse FILE is the raw SSE stream (curl -N ... -o FILE) captured "
        "inside the same record run; without it, requests get no tok/s\n"
        "example:\n"
        "  xdna-trace correlate demo.json --journal journal.txt "
        "--sse gen.jsonl\n"
        "trace must have been recorded with xdna-trace >= 0.4.1 (clock "
        "metadata + journal TZ offset); older traces are refused, "
        "never guessed at",
    )
    cor.add_argument("trace", help="trace JSON (must carry clock + TZ metadata)")
    cor.add_argument(
        "--journal", required=True, help="lemond journal text file"
    )
    cor.add_argument(
        "--sse",
        action="append",
        dest="sse",
        default=None,
        metavar="FILE",
        help="SSE .jsonl sidecar (repeatable; assigned to requests in "
        "journal order)",
    )
    cor.add_argument(
        "-o",
        "--output",
        default=None,
        metavar="OUT",
        help="merged JSON path (default TRACE-stem.correlated.json)",
    )

    doc = sub.add_parser(
        "doctor",
        help="pre-flight check: can the xdna-trace stack run here?",
    )
    _epilog(
        doc,
        "checks kernel/tracefs/tracepoints/accel/trace-cmd/lock "
        "(blocking) and sensors (warn-level). Verifies only this "
        "tool's prerequisites — not general NPU health. Some checks "
        "need root: re-run with sudo for the full picture.\n"
        "  xdna-trace doctor [--json]\n",
    )
    doc.add_argument(
        "--json", action="store_true", help="emit the report as JSON"
    )

    prb = sub.add_parser("probe", help="check tracepoint availability and drift")
    _epilog(
        prb,
        "requires root (tracefs is root-only on most distros):\n"
        "  sudo xdna-trace probe\n"
        "healthy output:\n"
        "  amdxdna tracepoints OK under /sys/kernel/tracing\n"
        "on drift it prints what differs and exits 2",
    )

    recov = sub.add_parser(
        "recover",
        help="restore tracepoint state from a record state file, or "
        "--reset to disable amdxdna tracepoints after a crash",
    )
    _epilog(
        recov,
        "requires root\n"
        "examples:\n"
        "  sudo xdna-trace recover demo.tracepoint-state.txt\n"
        "  sudo xdna-trace recover            # newest ./*.tracepoint-state.txt\n"
        "  sudo xdna-trace recover --reset    # last resort: disable all",
    )
    recov.add_argument(
        "state",
        nargs="?",
        default=None,
        help="state file from a record run (default: newest "
        "./xdna-trace-*.tracepoint-state.txt)",
    )
    recov.add_argument(
        "--reset",
        action="store_true",
        help="disable all amdxdna tracepoints and reset tracing "
        "(when no state file survives, e.g. after SIGKILL)",
    )
    recov.add_argument(
        "--force",
        action="store_true",
        help="proceed even when a capture lock is held (the running "
        "capture is believed dead)",
    )

    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 2
    if args.command == "doctor":
        from . import doctor

        return doctor.main(args)
    if args.command == "report":
        return report_mod.main(args)
    if args.command == "correlate":
        from . import correlate

        return correlate.main(args)
    if args.command == "record":
        from . import record

        return record.main(args)
    if args.command == "recover":
        from . import record

        return record.recover(args)
    if args.command == "probe":
        from . import tracepoints

        try:
            _, unknown = tracepoints.probe()
        except tracepoints.TracepointDrift as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        if unknown:
            print(
                "kernel has tracepoints this parser does not know "
                "(captured but not parsed): " + ", ".join(unknown)
            )
        print(f"amdxdna tracepoints OK under {tracepoints.SYSFS_ROOT}")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
