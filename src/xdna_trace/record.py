"""xdna-trace record — capture amdxdna tracepoints via trace-cmd.

Capture pattern (verified on trace-cmd 3.4.0, where `trace-cmd record`
+ SIGINT yields an eventless dat file):

    trace-cmd start -e amdxdna   -> workload -> trace-cmd stop
    trace-cmd extract -o P.dat   -> trace-cmd reset
    trace-cmd report P.dat       -> parsed -> P.json

Tracepoint enable state (the subsystem `enable` file AND every
per-event `enable`) is saved to `P.tracepoint-state.txt` BEFORE
enabling and restored in a `finally` — including on SIGINT/SIGTERM
and workload failure. If restore fails, the state file path is
printed loudly so the operator can restore manually.

Exit codes:
    0   success
    2   usage error, no root (non-interactive), or tracepoint drift
    3   trace-cmd failure
    4   export parsed zero amdxdna events (workload had no NPU
        activity)
    130 interrupted by SIGINT/SIGTERM
    N   the workload command's own exit status is propagated
"""
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime

from . import parse, tracepoints
from .spans import sample_clock
from .tracepoints import SUBSYSTEM

# Module-level so tests can inject a fake /sys root.
SYSFS_ROOT = tracepoints.SYSFS_ROOT

TRACE_CMD = "trace-cmd"
STATE_SUFFIX = ".tracepoint-state.txt"
DAT_SUFFIX = ".dat"
JSON_SUFFIX = ".json"


class TraceCmdError(RuntimeError):
    """A trace-cmd invocation failed."""


class SignalExit(Exception):
    """SIGINT/SIGTERM was delivered mid-capture."""


def _read_enable(path):
    with open(path) as fh:
        return fh.read().strip()


def _write_enable(path, value):
    with open(path, "w") as fh:
        fh.write(value + "\n")


def _event_dirs(sysfs_root=None):
    sysfs_root = SYSFS_ROOT if sysfs_root is None else sysfs_root
    base = os.path.join(sysfs_root, "events", SUBSYSTEM)
    try:
        return [
            (name, os.path.join(base, name, "enable"))
            for name in sorted(os.listdir(base))
            if os.path.isdir(os.path.join(base, name))
        ]
    except OSError:
        return []


def save_state(sysfs_root=None):
    """Snapshot subsystem + per-event enable values."""
    sysfs_root = SYSFS_ROOT if sysfs_root is None else sysfs_root
    state = {"subsystem": _read_enable(os.path.join(sysfs_root, "events", SUBSYSTEM, "enable")),
             "events": {}}
    for name, path in _event_dirs(sysfs_root):
        state["events"][name] = _read_enable(path)
    return state


def restore_state(state, sysfs_root=None):
    """Write saved enable values back. Returns list of failures."""
    sysfs_root = SYSFS_ROOT if sysfs_root is None else sysfs_root
    failures = []
    subsys = os.path.join(sysfs_root, "events", SUBSYSTEM, "enable")
    try:
        _write_enable(subsys, state["subsystem"])
    except OSError as exc:
        failures.append(f"{subsys}: {exc}")
    for name, value in state["events"].items():
        path = os.path.join(sysfs_root, "events", SUBSYSTEM, name, "enable")
        try:
            _write_enable(path, value)
        except OSError as exc:
            failures.append(f"{path}: {exc}")
    return failures


def _run(argv, capture=False):
    proc = subprocess.run(
        argv,
        stdout=subprocess.PIPE if capture else None,
        stderr=None,
        text=True,
    )
    if proc.returncode != 0:
        raise TraceCmdError(
            f"{' '.join(argv)} exited {proc.returncode}"
        )
    return proc


def _run_workload(cmd, duration):
    if cmd:
        return subprocess.run(cmd).returncode
    time.sleep(duration or 0)
    return 0


def _install_signal_handlers():
    def handler(signum, _frame):
        raise SignalExit(signum)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, handler)


def _reexec_sudo(argv):
    """Re-exec ourselves under sudo; only reached when euid != 0.

    On success execvp never returns. Returns only if sudo is
    unavailable (message already printed).
    """
    full = ["sudo", sys.executable, "-m", "xdna_trace.cli"] + argv
    try:
        os.execvp(full[0], full)
    except FileNotFoundError:
        print(
            "xdna-trace record requires root and sudo is not available; "
            "re-run with sudo.",
            file=sys.stderr,
        )


def main(args):
    cmd = list(args.cmd or [])
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if args.duration is not None and cmd:
        print("error: --duration and a workload command are mutually exclusive",
              file=sys.stderr)
        return 2
    if not cmd and args.duration is None:
        print("error: specify --duration S or a workload after '--'",
              file=sys.stderr)
        return 2

    if os.geteuid() != 0:
        sudo_argv = ["record"]
        if args.duration is not None:
            sudo_argv += ["--duration", str(args.duration)]
        if args.prefix:
            sudo_argv += ["-o", args.prefix]
        if cmd:
            sudo_argv += ["--"] + cmd
        _reexec_sudo(sudo_argv)
        return 2  # exec failed (sudo unavailable, non-interactive)

    prefix = args.prefix or f"./xdna-trace-{datetime.now():%Y%m%d-%H%M%S}"
    dat = prefix + DAT_SUFFIX
    json_path = prefix + JSON_SUFFIX
    state_path = prefix + STATE_SUFFIX

    out_dir = os.path.dirname(os.path.abspath(prefix))
    os.makedirs(out_dir, exist_ok=True)

    # SPEC A.1.5 drift check (live mode only): fail before touching state.
    try:
        tracepoints.probe(SYSFS_ROOT)
    except tracepoints.TracepointDrift as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    # Save state BEFORE enabling anything.
    try:
        state = save_state(SYSFS_ROOT)
    except OSError as exc:
        print(f"error: cannot read tracepoint state under {SYSFS_ROOT}: {exc}",
              file=sys.stderr)
        return 2
    with open(state_path, "w") as fh:
        json.dump(state, fh, indent=1, sort_keys=True)

    _install_signal_handlers()
    exit_code = 0
    started = False
    interrupted = False
    try:
        try:
            # SPEC M-A2: sample the clock pair BEFORE tracing starts so
            # the realtime<->monotonic offset covers the whole capture.
            clock = sample_clock()
            _run([TRACE_CMD, "start", "-e", SUBSYSTEM])
            started = True
            workload_rc = _run_workload(cmd, args.duration)
        except SignalExit:
            interrupted = True
        finally:
            if started:
                try:
                    _run([TRACE_CMD, "stop"])
                except TraceCmdError:
                    pass  # extract will surface it if tracing is stuck
        if interrupted:
            exit_code = 130
        else:
            _run([TRACE_CMD, "extract", "-o", dat])
            # NB: trace-cmd 3.4.0's `reset` takes no -e; bare reset
            # disables tracing+events. True restoration of the prior
            # enable state is done by _restore_state() in the finally.
            _run([TRACE_CMD, "reset"])
            proc = _run([TRACE_CMD, "report", dat], capture=True)
            trace, stats = parse.parse_report(proc.stdout.splitlines())
            trace["clock"] = clock
            with open(json_path, "w") as fh:
                parse.dump(trace, fh)
            if stats["exported"] == 0:
                print(
                    "warning: zero amdxdna events in the export — "
                    "the workload had no NPU activity",
                    file=sys.stderr,
                )
                exit_code = 4
            elif workload_rc != 0:
                exit_code = workload_rc
    except TraceCmdError as exc:
        print(f"error: {exc}", file=sys.stderr)
        exit_code = 3
    finally:
        failures = restore_state(state, SYSFS_ROOT)
        if failures:
            print(
                f"ERROR: tracepoint state restore failed; saved state is in "
                f"{state_path} — restore manually",
                file=sys.stderr,
            )
            for f in failures:
                print(f"  {f}", file=sys.stderr)
            if exit_code == 0:
                exit_code = 3
    return exit_code
