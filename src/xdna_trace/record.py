"""xdna-trace record — capture amdxdna tracepoints via trace-cmd.

Capture pattern (verified on trace-cmd 3.4.0, where `trace-cmd record`
+ SIGINT yields an eventless dat file):

    trace-cmd start -e amdxdna   -> workload -> trace-cmd stop
    trace-cmd extract -o P.dat   -> trace-cmd reset
    trace-cmd report P.dat       -> parsed -> P.json

Privilege model (v0.3.1, per external code review):

- `record` requires root and NEVER auto-escalates: without root it
  fails fast with the exact `sudo ...` command to re-run.
- When invoked via sudo (SUDO_UID/SUDO_GID present), the user's
  workload command is run with privileges DROPPED back to the
  invoking user (tracing stays root, the workload does not).
- Output artifacts (.json/.dat/.tracepoint-state.txt) are chowned
  back to the invoking user so no root-owned files litter $HOME.

Signal handling (v0.3.1): the handler does not raise out of
subprocess internals. It sets a flag and forwards the signal to the
active child (workload or trace-cmd); the main loop checks the flag
at well-defined checkpoints and unwinds through the same
finally-restore path as every other exit.

Tracepoint enable state (the subsystem `enable` file AND every
per-event `enable`) is saved to `P.tracepoint-state.txt` BEFORE
enabling anything and restored in a `finally` — on success, workload
failure, SIGINT/SIGTERM, and trace-cmd failure. Restoration order
matters (v0.3.1): per-event files are written FIRST, the subsystem
aggregate LAST, and a saved "X" (mixed) subsystem value is never
written (sysfs accepts only 0/1; the per-event writes reproduce the
mixed state). If restore fails, the state file path is printed loudly
so the operator can restore manually — or run `xdna-trace recover`.

Exit codes:
    0       success
    2       usage error, no root, or tracepoint drift
    3       trace-cmd failure (incl. state restore failure)
    4       export parsed zero amdxdna events (no NPU activity)
    130     interrupted by SIGINT (128+signum)
    143     interrupted by SIGTERM (128+signum)
    N       the workload command's own exit status is propagated
"""
import fcntl
import json
import math
import re
import os
import pwd
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import time
from datetime import datetime

from . import parse, paths, power, tracepoints
from .spans import sample_clock
from .tracepoints import SUBSYSTEM

# Module-level so tests can inject a fake /sys root. Root ALWAYS
# uses the hardcoded default; the env seam is honored only when not
# running as root. doctor and the commands read the same roots so
# they cannot disagree about what "present" means.
DEFAULT_SYSFS_ROOT = tracepoints.DEFAULT_SYSFS_ROOT
DEFAULT_LOCK_PATH = "/run/xdna-trace.lock"


def _record_sysfs_root(euid=None):
    return paths.seam_path("XDNA_TRACE_SYSFS_ROOT", DEFAULT_SYSFS_ROOT, euid)


def _record_lock_path(euid=None):
    return paths.seam_path("XDNA_TRACE_LOCK_PATH", DEFAULT_LOCK_PATH, euid)


SYSFS_ROOT = _record_sysfs_root()

# Single-writer lock for global, destructive ftrace state. Two
# concurrent records (or record vs perf/bpftrace fiddling with
# tracefs) interleave save/enable/restore and trace-cmd reset.
LOCK_PATH = _record_lock_path()


def _acquire_capture_lock(path=None):
    """Non-blocking exclusive lock held for the whole capture.

    Returns (lock_fh, error): (fh, None) on success, (None, None)
    when another capture holds the lock, (None, message) when the
    lock cannot be used at all (read-only /run, odd permissions, a
    symlink/FIFO/device at the lock path) — callers must not treat
    that as 'capture in progress'.
    """
    path = LOCK_PATH if path is None else path
    try:
        fd = os.open(
            path,
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o600,
        )
    except OSError as exc:
        return None, f"cannot open capture lock {path}: {exc}"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            os.close(fd)
            return None, (
                f"cannot use capture lock {path}: not a regular file"
            )
        os.fchmod(fd, 0o600)
        fh = os.fdopen(fd, "r+")
    except OSError as exc:
        try:
            os.close(fd)
        except OSError:
            pass
        return None, f"cannot open capture lock {path}: {exc}"
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None, None
    return fh, None

_TRACE_CMD_NAME = "trace-cmd"
TRACE_CMD = _TRACE_CMD_NAME  # resolved to absolute per run (S4); reset per run


def _require_trace_cmd():
    """Fail with a one-line error when trace-cmd is absent (F-02).

    Checked BEFORE any state is touched: recover in particular must
    never die with a raw traceback mid-run — it is the rescue tool.
    """
    global TRACE_CMD
    resolved = shutil.which(TRACE_CMD)
    if resolved is None:
        print(
            f"error: {TRACE_CMD} not found on PATH — install "
            "trace-cmd >= 3.4",
            file=sys.stderr,
        )
        return False
    # S4: root must not re-resolve PATH on every invocation
    TRACE_CMD = resolved
    return True


STATE_SUFFIX = ".tracepoint-state.txt"
DAT_SUFFIX = ".dat"
JSON_SUFFIX = ".json"

# Signal state: set by the handler, read at checkpoints. Never raise
# from the handler itself (an exception mid-subprocess.run orphans
# the child and can wedge trace-cmd ring-buffer state).
_interrupted_sig = None
_active_child = None


class TraceCmdError(RuntimeError):
    """A trace-cmd invocation failed (stderr attached when captured)."""


def _read_enable(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read().strip()


def _write_enable(path, value):
    # O_NOFOLLOW: restore_state writes paths derived from a state
    # file that may be user-owned (recover reads it as root); a
    # symlink planted there must not turn this into an arbitrary
    # root write.
    fd = os.open(path, os.O_WRONLY | os.O_NOFOLLOW | os.O_TRUNC)
    try:
        os.write(fd, (value + "\n").encode())
    finally:
        os.close(fd)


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
    state = {
        "subsystem": _read_enable(
            os.path.join(sysfs_root, "events", SUBSYSTEM, "enable")
        ),
        "events": {},
    }
    for name, path in _event_dirs(sysfs_root):
        state["events"][name] = _read_enable(path)
    return state


def restore_state(state, sysfs_root=None):
    """Write saved enable values back. Returns list of failures.

    Order (v0.3.1): per-event files FIRST, subsystem aggregate LAST.
    Writing 1 to the subsystem enable enables EVERY event in it, so
    subsystem-first would clobber per-event values; per-event-first
    reproduces the exact prior state and the subsystem aggregate
    follows. A saved subsystem value of "X" (mixed) is never written
    — sysfs accepts only 0/1 — because the per-event writes already
    reproduce it.
    """
    sysfs_root = SYSFS_ROOT if sysfs_root is None else sysfs_root
    live = dict(_event_dirs(sysfs_root))
    failures = []
    for name, value in state.get("events", {}).items():
        path = os.path.join(sysfs_root, "events", SUBSYSTEM, name, "enable")
        # S3: the state file may be user-owned (record chowns it back);
        # root must never treat its keys as trusted path components.
        if not re.fullmatch(r"[A-Za-z0-9_]+", str(name)) or name not in live:
            failures.append(f"{name}: not a known amdxdna event; refused")
            continue
        if value not in ("0", "1"):
            failures.append(f"{path}: unrestorable saved value {value!r}")
            continue
        try:
            _write_enable(path, value)
        except OSError as exc:
            failures.append(f"{path}: {exc}")
    subsys = os.path.join(sysfs_root, "events", SUBSYSTEM, "enable")
    subsys_value = state.get("subsystem")
    if subsys_value in ("0", "1"):
        try:
            _write_enable(subsys, subsys_value)
        except OSError as exc:
            failures.append(f"{subsys}: {exc}")
    elif subsys_value not in ("X", None):
        failures.append(f"{subsys}: unrestorable saved value {subsys_value!r}")
    return failures


def _run(argv, capture=False):
    """Run a trace-cmd step; never raise from a signal handler.

    stderr is captured and attached to TraceCmdError so failures are
    diagnosable ("exited 1" alone tells the operator nothing).
    """
    global _active_child
    proc = subprocess.Popen(
        argv,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE,
        text=True,
    )
    _active_child = proc
    try:
        out, err = proc.communicate()
    finally:
        _active_child = None
    if proc.returncode != 0:
        msg = f"{' '.join(argv)} exited {proc.returncode}"
        if err and err.strip():
            msg += f": {err.strip()}"
        raise TraceCmdError(msg)
    return out


_ARTIFACT_OPEN_FLAGS = (
    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
)


def _open_output_dir(out_dir):
    """Open/create the output directory and keep a dir_fd.

    All artifact creation and ownership changes are done relative to
    this fd, never by path string. Returns (dir_fd, created, stat).
    """
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
    created = not os.path.isdir(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    dir_fd = os.open(out_dir, flags)
    try:
        st = os.fstat(dir_fd)
        if not stat.S_ISDIR(st.st_mode):
            raise NotADirectoryError(out_dir)
    except BaseException:
        os.close(dir_fd)
        raise
    return dir_fd, created, st


def _sudo_owner_ids():
    """(uid, gid) to chown output artifacts to under sudo, or None."""
    if os.geteuid() != 0:
        return None
    uid_s = os.environ.get("SUDO_UID")
    gid_s = os.environ.get("SUDO_GID")
    if not uid_s or not gid_s:
        return None
    try:
        uid, gid = int(uid_s), int(gid_s)
    except ValueError:
        return None
    if uid < 0 or gid < 0:
        return None
    return uid, gid


def _fchown_fd(fd, owner):
    """Best-effort fchown while fd is open; ownership is convenience."""
    if owner is None:
        return
    try:
        os.fchown(fd, owner[0], owner[1])
    except OSError:
        pass


def _create_artifact_fd(dir_fd, name):
    """Create a new artifact relative to dir_fd, refusing symlinks and
    overwrites (O_NOFOLLOW|O_CREAT|O_EXCL)."""
    return os.open(name, _ARTIFACT_OPEN_FLAGS, 0o644, dir_fd=dir_fd)


def _open_artifact(dir_fd, name, chown_target=None):
    """Open a new artifact via dir_fd, fchowning it while still open."""
    fd = _create_artifact_fd(dir_fd, name)
    try:
        _fchown_fd(fd, chown_target)
        return os.fdopen(fd, "w", encoding="utf-8")
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        raise


def _refuse_existing_outputs(dat, json_path, state_path, power_path):
    """Refuse to overwrite any prior capture artifact, symlinked or
    not. Record has no business clobbering files, and symlinked output
    paths are the classic root-write attack."""
    existing = [p for p in (dat, json_path, state_path, power_path)
                if os.path.lexists(p)]
    if existing:
        print(
            "error: refusing to overwrite existing output file(s):\n  "
            + "\n  ".join(existing)
            + "\nchoose a different -o prefix (or move the old capture)",
            file=sys.stderr,
        )
        return True
    return False


_ENV_SCRUB = (
    # dynamic-linker and interpreter injection vectors
    "LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT", "LD_BIND_NOW",
    "LD_DEBUG", "LD_DEBUG_OUTPUT",
    "DYLD_INSERT_LIBRARIES", "DYLD_LIBRARY_PATH", "DYLD_FRAMEWORK_PATH",
    "PYTHONPATH", "PYTHONSTARTUP", "PYTHONHOME", "PYTHONINSPECT",
    "PYTHONBREAKPOINT", "PYTHONFAULTHANDLER", "PYTHONWARNINGS",
    # test/root seams — the workload must not inherit privileged-path
    # overrides even though root code ignores them independently
    "XDNA_TRACE_SYSFS_ROOT", "XDNA_TRACE_LOCK_PATH",
    "XDNA_TRACE_ACCEL_ROOT",
    # sudo's own bookkeeping — the workload is not sudo anymore
    "SUDO_COMMAND", "SUDO_USER", "SUDO_UID", "SUDO_GID", "SUDO_PS1",
)


def _workload_env(uid):
    """Environment for the dropped-privilege workload: root's env
    minus injection vectors and sudo remnants, with HOME/USER/LOGNAME
    set to the target account (not /root)."""
    env = {k: v for k, v in os.environ.items() if k not in _ENV_SCRUB}
    try:
        pw = pwd.getpwuid(uid)
        env["HOME"] = pw.pw_dir
        env["USER"] = env["LOGNAME"] = pw.pw_name
    except KeyError:
        env.pop("HOME", None)  # no passwd entry -> do NOT inherit /root
        env["USER"] = env["LOGNAME"] = str(uid)
    return env


def _sudo_target_ids():
    """(uid, gid) to run the workload as, when invoked via sudo.

    Returns (None, None) otherwise (root console, sudo -i). The tracer
    itself stays root; the user's workload command does not run as
    root. Supplementary groups are always dropped (extra_groups=[]).
    """
    uid_s = os.environ.get("SUDO_UID")
    gid_s = os.environ.get("SUDO_GID")
    if os.geteuid() == 0 and uid_s and gid_s:
        uid, gid = int(uid_s), int(gid_s)
        if uid != 0:
            return uid, gid
    return None, None

def _run_workload(cmd, duration):
    """Run the user's workload (privileges dropped) or sleep it out.

    The sleep path polls the interrupt flag so SIGINT terminates a
    long --duration capture promptly instead of at the next syscall.
    """
    global _active_child
    if cmd and _interrupted_sig is not None:
        # B-05: the interrupt arrived during trace-cmd startup; do not
        # launch the workload after the user already stopped the run.
        return -_interrupted_sig
    if cmd:
        uid, gid = _sudo_target_ids()
        env = _workload_env(uid) if uid is not None else None
        # C-level credential set (Popen user=/group=/extra_groups=),
        # never preexec_fn: preexec_fn runs Python after fork(), which
        # is documented unsafe while the power-sampler thread is live
        # (NSS lookups can take locks the other thread holds).
        # umask: the child inherits ours; the parent switches to 022 for
        # the spawn window and restores immediately.
        old_umask = os.umask(0o022)
        try:
            proc = subprocess.Popen(
                cmd, env=env,
                user=uid, group=gid,
                extra_groups=[] if uid is not None else None,
            )
        finally:
            os.umask(old_umask)
        _active_child = proc
        try:
            return proc.wait()
        finally:
            _active_child = None
    end = time.monotonic() + (duration or 0)
    while True:
        remaining = end - time.monotonic()
        if remaining <= 0 or _interrupted_sig is not None:
            return 0
        time.sleep(min(0.2, remaining))


def _install_signal_handlers():
    def handler(signum, _frame):
        # Set the flag; forward to the active child so it terminates
        # promptly; the main loop unwinds at the next checkpoint.
        # Never raise here — an exception inside subprocess internals
        # orphans the child (review v0.3.1 finding).
        global _interrupted_sig
        if _interrupted_sig is None:
            _interrupted_sig = signum
        child = _active_child
        if child is not None:
            try:
                child.send_signal(signum)
            except (ProcessLookupError, ValueError):
                pass

    # SIGHUP: terminal closed mid-capture (ssh drop, laptop lid) — the
    # default action would skip restore and leave ftrace modified.
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
        signal.signal(sig, handler)


def _suggest_sudo_command(args, cmd):
    argv = ["sudo", "xdna-trace", "record"]
    if args.duration is not None:
        argv += ["--duration", str(args.duration)]
    if args.prefix:
        argv += ["-o", args.prefix]
    if cmd:
        argv += ["--"] + cmd
    return " ".join(shlex.quote(a) for a in argv)


def main(args):
    global _interrupted_sig, _active_child, TRACE_CMD
    _interrupted_sig = None
    _active_child = None
    # per-run reset: resolve PATH once at the top of THIS run, then
    # exec the absolute path for every invocation in the run
    TRACE_CMD = _TRACE_CMD_NAME

    cmd = list(args.cmd or [])
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if args.duration is not None and cmd:
        print(
            "error: --duration and a workload command are mutually exclusive",
            file=sys.stderr,
        )
        return 2
    if not cmd and args.duration is None:
        print("error: specify --duration S or a workload after '--'", file=sys.stderr)
        return 2
    if args.duration is not None and not (
        math.isfinite(args.duration) and args.duration > 0
    ):
        # F-04: a no-op capture would still cycle global ftrace state
        # as root; refuse before anything is touched.
        print("error: --duration must be a finite number > 0", file=sys.stderr)
        return 2

    if os.geteuid() != 0:
        # v0.3.1: no silent privilege escalation. Fail fast with the
        # exact command to re-run (perf/trace-cmd norm).
        print(
            "error: xdna-trace record requires root.\n"
            f"  re-run as: {_suggest_sudo_command(args, cmd)}\n"
            "(the workload itself is run with privileges dropped to "
            "your user; see README)",
            file=sys.stderr,
        )
        return 2
    if not _require_trace_cmd():
        return 2

    prefix = args.prefix or f"./xdna-trace-{datetime.now():%Y%m%d-%H%M%S}"
    dat = prefix + DAT_SUFFIX
    json_path = prefix + JSON_SUFFIX
    state_path = prefix + STATE_SUFFIX
    power_path = prefix + power.POWER_SUFFIX
    base_name = os.path.basename(os.path.abspath(prefix))
    dat_name = base_name + DAT_SUFFIX
    json_name = base_name + JSON_SUFFIX
    state_name = base_name + STATE_SUFFIX
    power_name = base_name + power.POWER_SUFFIX
    if _refuse_existing_outputs(dat, json_path, state_path, power_path):
        return 2

    lock_fh, lock_err = _acquire_capture_lock()
    if lock_err is not None:
        print(f"error: {lock_err}", file=sys.stderr)
        return 2
    if lock_fh is None:
        print(
            f"error: another xdna-trace capture is in progress "
            f"(lock: {LOCK_PATH}); concurrent captures would corrupt "
            f"each other's tracepoint save/restore and trace-cmd state",
            file=sys.stderr,
        )
        return 2

    out_dir = os.path.dirname(os.path.abspath(prefix))
    if os.path.realpath(out_dir) != os.path.abspath(out_dir):
        print(
            f"error: output directory path contains a symlink "
            f"component ({out_dir} resolves to "
            f"{os.path.realpath(out_dir)}). A root write into a "
            f"symlinked directory is a symlink-attack vector, so "
            f"record requires a real directory. If your path is a "
            f"trusted convenience symlink (NixOS-style HOME, a "
            f"linked work dir), pass its resolved path instead",
            file=sys.stderr,
        )
        lock_fh.close()
        return 2
    try:
        dir_fd, out_dir_created, dir_stat = _open_output_dir(out_dir)
    except OSError as exc:
        print(f"error: cannot open output directory {out_dir}: {exc}",
              file=sys.stderr)
        lock_fh.close()
        return 2

    chown_owner = _sudo_owner_ids()
    artifact_owner = None
    if chown_owner is not None:
        uid, gid = chown_owner
        if out_dir_created:
            try:
                os.fchown(dir_fd, uid, gid)
                artifact_owner = chown_owner
            except OSError as exc:
                print(
                    f"warning: cannot chown created output directory "
                    f"{out_dir} to uid {uid}: {exc}; artifacts will "
                    "remain root-owned",
                    file=sys.stderr,
                )
        elif dir_stat.st_uid == uid:
            artifact_owner = chown_owner
        else:
            print(
                f"note: output directory {out_dir} is owned by uid "
                f"{dir_stat.st_uid}, not invoking user uid {uid}; "
                "output artifacts will remain root-owned",
                file=sys.stderr,
            )

    # drift check (live mode only): fail before touching
    # state when parser-required events are missing; warn on unknown
    # (kernel newer than parser — captured, counted, reported).
    try:
        _, unknown_events = tracepoints.probe(SYSFS_ROOT)
    except tracepoints.TracepointDrift as exc:
        print(f"error: {exc}", file=sys.stderr)
        os.close(dir_fd)
        lock_fh.close()
        return 2
    if unknown_events:
        print(
            "warning: kernel has amdxdna tracepoints this parser does "
            "not know (captured but not parsed): "
            + ", ".join(unknown_events),
            file=sys.stderr,
        )

    # F-08: disclose global side effects at run time, not just in the
    # README — a user running perf/bpftrace finds out here, not after.
    print(
        "note: this capture enables the amdxdna tracepoint subsystem "
        "and runs 'trace-cmd reset' — system-wide ftrace state; any "
        "other active tracer on this machine will be disturbed.",
        file=sys.stderr,
    )

    # Save state BEFORE enabling anything.
    try:
        state = save_state(SYSFS_ROOT)
    except OSError as exc:
        print(
            f"error: cannot read tracepoint state under {SYSFS_ROOT}: {exc}",
            file=sys.stderr,
        )
        os.close(dir_fd)
        lock_fh.close()
        return 2
    try:
        with _open_artifact(dir_fd, state_name, artifact_owner) as fh:
            json.dump(state, fh, indent=1, sort_keys=True)
    except OSError as exc:
        print(f"error: cannot write {state_path}: {exc}", file=sys.stderr)
        os.close(dir_fd)
        lock_fh.close()
        return 2

    # Pre-create the .dat so trace-cmd extract cannot be aimed at a
    # symlink planted during the (possibly minutes-long) workload.
    # extract re-opens the path, so we also verify the inode identity
    # immediately before the call (dat_st_dev/dat_st_ino); a swap in
    # the microseconds between check and open remains theoretically
    # possible and is documented in SECURITY.md — do not point record
    # at directories writable by untrusted users.
    dat_created = False
    try:
        dat_fd = _create_artifact_fd(dir_fd, dat_name)
        try:
            dat_stat = os.fstat(dat_fd)
            _fchown_fd(dat_fd, artifact_owner)
        finally:
            os.close(dat_fd)
        dat_created = True
    except OSError as exc:
        print(f"error: cannot create {dat}: {exc}", file=sys.stderr)
        os.close(dir_fd)
        lock_fh.close()
        return 2

    _install_signal_handlers()
    exit_code = 0
    started = False
    workload_rc = None
    marker_fh = None
    clock = None
    sampler = power.PowerSampler()
    sampler_started = False
    try:
        # sample the clock pair BEFORE tracing starts so
        # the realtime<->monotonic offset covers the whole capture.
        clock = sample_clock()
        _run([TRACE_CMD, "start", "-e", SUBSYSTEM])
        started = True
        # v0.6.0 overlay: sample power/clock alongside the trace; the
        # sidecar is written in the finally with the FINAL clock dict
        # (drift calibration happens after extraction).
        sampler.start()
        sampler_started = True
        # Calibrate: the ftrace clock ([local] sched_clock) can drift
        # from CLOCK_MONOTONIC (observed ~2.1 s on a 46 h boot), so
        # bracket the capture with trace_marker events whose wall/mono
        # we know exactly; parse computes the true offset from them.
        try:
            marker_fd = os.open(
                os.path.join(SYSFS_ROOT, "trace_marker"),
                os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
            )
        except OSError:
            marker_fh = None
        else:
            try:
                marker_fh = os.fdopen(marker_fd, "w")
            except OSError:
                os.close(marker_fd)
                marker_fh = None
        if marker_fh is not None:
            try:
                marker_fh.write(
                    f"XDNA-TRACE-MARK wall={time.time_ns()} "
                    f"mono={time.monotonic_ns()}\n"
                )
                marker_fh.flush()
            except OSError:
                try:
                    marker_fh.close()
                except OSError:
                    pass
                marker_fh = None
        workload_rc = _run_workload(cmd, args.duration)

        if marker_fh is not None:
            try:
                marker_fh.write(
                    f"XDNA-TRACE-MARK wall={time.time_ns()} "
                    f"mono={time.monotonic_ns()}\n"
                )
                marker_fh.flush()
            except OSError:
                pass
        _run([TRACE_CMD, "stop"])
        started = False
        st = os.stat(dat, follow_symlinks=False)
        if (st.st_dev, st.st_ino) != (dat_stat.st_dev, dat_stat.st_ino):
            raise TraceCmdError(
                f"{dat} was replaced while the capture ran "
                "(possible symlink attack); refusing to write over "
                "the replacement — the trace events are still in "
                "the buffer but cannot be extracted safely"
            )
        _run([TRACE_CMD, "extract", "-o", dat])
        # NB: trace-cmd 3.4.0's `reset` takes no -e; bare reset
        # disables tracing+events. True restoration of the prior
        # enable state is done by restore_state() in the finally.
        # The .dat is durable from extract onward — a later
        # report/parse failure cannot destroy evidence.
        _run([TRACE_CMD, "reset"])
        proc_out = _run([TRACE_CMD, "report", dat], capture=True)
        trace, stats = parse.parse_report(proc_out.splitlines())
        cal = stats.get("clock_marker")
        if cal:
            # wall = ft_ts + offset; consumers derive
            # mono = wall - (realtime - monotonic) = ft_ts exactly,
            # even when the ftrace clock drifts from monotonic.
            clock = {
                "realtime_ns": cal["ft_mono_ns"] + cal["offset_ns"],
                "monotonic_ns": cal["ft_mono_ns"],
                "offset_source": "trace_marker",
                "drift_ns": cal["drift_ns"],
            }
        else:
            clock["offset_source"] = "clock_sample"
            if stats.get("markers") == 1:
                print(
                    "warning: only one calibration marker survived — "
                    "clock offset uses the sampled clock pair",
                    file=sys.stderr,
                )
        trace["clock"] = clock
        # F-01: journal timestamps are naive local time; embed the
        # capture host's UTC offset AND zone identity so correlate
        # can REFUSE a mismatch instead of silently mis-joining.
        # correlate compares the offset AT THE RECORDED INSTANT
        # (realtime_ns re-derived under the running TZ), which is
        # DST-safe: same zone, different season, offsets agree.
        # stamped at the capture-start instant so a capture
        # crossing a DST transition compares like with like
        local = time.localtime(clock["realtime_ns"] / 1e9)
        trace["clock"]["journal_tz_offset_s"] = local.tm_gmtoff
        trace["clock"]["journal_tz_name"] = list(time.tzname)
        try:
            with _open_artifact(dir_fd, json_name, artifact_owner) as fh:
                parse.dump(trace, fh)
        except OSError as exc:
            raise TraceCmdError(
                f"cannot write {json_path} (file appeared or was "
                f"replaced while the capture ran): {exc}"
            ) from None
        print(
            f"trace: {json_path} "
            f"({stats['exported']} events, "
            f"{stats.get("job_bars", 0)} job bars)"
        )
        if stats["exported"] == 0:
            print(
                "warning: zero amdxdna events in the export — "
                "the workload had no NPU activity. If your workload "
                "should have used the NPU, check that it actually "
                "succeeded: where its output landed depends on how "
                "it was invoked (with curl -o FILE, e.g. the HTTP "
                "error body is in FILE, not on your terminal)",
                file=sys.stderr,
            )
            exit_code = 4
        elif workload_rc != 0:
            # a workload killed by signal N has wait() rc = -N;
            # shell convention is 128+N, not two's-complement
            if workload_rc < 0:
                workload_rc = 128 - workload_rc
            exit_code = workload_rc
    except TraceCmdError as exc:
        print(f"error: {exc}", file=sys.stderr)
        exit_code = 3
    finally:
        if sampler_started:
            sampler.stop()
        if started:
            try:
                _run([TRACE_CMD, "stop"])
            except TraceCmdError:
                pass  # extract would surface it; here we only restore
        failures = restore_state(state, SYSFS_ROOT)
        if failures:
            print(
                f"ERROR: tracepoint state restore failed; saved state is in "
                f"{state_path} — restore manually or run "
                f"'xdna-trace recover {state_path}'",
                file=sys.stderr,
            )
            for f in failures:
                print(f"  {f}", file=sys.stderr)
            if exit_code == 0:
                exit_code = 3
        # v0.6.0: power sidecar — written with the final clock dict;
        # on early failure (before tracing started) there are no
        # samples, so the file is only written when sampling began.
        if sampler_started:
            try:
                with _open_artifact(dir_fd, power_name) as fh:
                    n_ok, n_err = sampler.write_sidecar(fh, clock)
                    if n_ok:
                        _fchown_fd(fh.fileno(), artifact_owner)
                if n_err:
                    print(
                        f"warning: {n_err} power sample(s) failed "
                        "(recorded in the sidecar)",
                        file=sys.stderr,
                    )
                if not n_ok:
                    os.unlink(power_name, dir_fd=dir_fd)
            except OSError as exc:
                print(f"warning: cannot write {power_path}: {exc} — "
                      "energy figures will be unavailable",
                      file=sys.stderr)
        if marker_fh is not None:
            marker_fh.close()
        if (dat_created and not started
                and exit_code in (3, 130)):
            # a failed capture leaves the pre-created empty .dat behind
            # only if nothing replaced it; remove our empty file to
            # avoid confusing recover/refuse logic on re-run
            try:
                try:
                    os.stat(json_name, dir_fd=dir_fd,
                            follow_symlinks=False)
                    json_exists = True
                except FileNotFoundError:
                    json_exists = False
                if not json_exists:
                    st = os.stat(dat_name, dir_fd=dir_fd,
                                 follow_symlinks=False)
                    if ((st.st_dev, st.st_ino)
                            == (dat_stat.st_dev, dat_stat.st_ino)
                            and st.st_size == 0):
                        os.unlink(dat_name, dir_fd=dir_fd)
            except OSError:
                pass
        os.close(dir_fd)
        lock_fh.close()

    if _interrupted_sig is not None and exit_code in (0, 3, 4):
        exit_code = 128 + _interrupted_sig
    return exit_code


def recover(args):
    global TRACE_CMD
    """xdna-trace recover — escape hatch for wedged tracepoint state.

    Restores tracepoint enable state from a saved state file (the
    .tracepoint-state.txt written by every record run), or with
    --reset disables all amdxdna tracepoints outright when no state
    file survives (e.g. after SIGKILL).
    """
    TRACE_CMD = _TRACE_CMD_NAME
    if os.geteuid() != 0:
        print(
            "error: xdna-trace recover requires root; re-run with sudo",
            file=sys.stderr,
        )
        return 2
    if not _require_trace_cmd():
        return 2

    # F-07: a live capture holds the lock; recover must not silently
    # disable the running capture's tracepoints. SECURITY.md documents
    # the limitation; here the operator is warned at the moment of
    # misuse. --force preserves the deliberate wedged-capture escape.
    lock_fh, lock_err = _acquire_capture_lock()
    if lock_err is not None and not (args.force or args.reset):
        # B-02: recover is the rescue tool; a lock-open failure (odd
        # permissions, a symlink at the lock path) must not lock the
        # operator out of the escape hatch. --force / --reset bypass.
        print(
            f"error: cannot open capture lock {LOCK_PATH}: {lock_err}. "
            "Re-run with --force (or --reset) to proceed anyway.",
            file=sys.stderr,
        )
        return 2
    if lock_fh is None and not args.force:
        print(
            f"error: a capture appears to be in progress (lock: "
            f"{LOCK_PATH}); recover would disturb its tracepoint "
            "state. Re-run with --force if that capture is dead.",
            file=sys.stderr,
        )
        return 2
    # the lock (when held) is released at the end of recover: releasing
    # before the enable writes finish would let a new record snapshot
    # half-restored state

    if args.reset:
        base = os.path.join(SYSFS_ROOT, "events", SUBSYSTEM)
        failures = []
        for name, path in _event_dirs():
            try:
                _write_enable(path, "0")
            except OSError as exc:
                failures.append(f"{path}: {exc}")
        try:
            _write_enable(os.path.join(base, "enable"), "0")
        except OSError as exc:
            failures.append(f"{os.path.join(base, 'enable')}: {exc}")
        try:
            _run([TRACE_CMD, "reset"])
        except TraceCmdError as exc:
            failures.append(f"trace-cmd reset: {exc}")
        if failures:
            for f in failures:
                print(f"error: {f}", file=sys.stderr)
            return 3
        print("amdxdna tracepoints disabled; tracing reset")
        return 0

    state_path = args.state
    if state_path is None:
        import glob

        candidates = glob.glob("./xdna-trace-*.tracepoint-state.txt")
        if not candidates:
            print(
                "error: no state file given and none found "
                "(./xdna-trace-*.tracepoint-state.txt); "
                "use --reset to disable amdxdna tracepoints outright",
                file=sys.stderr,
            )
            return 2
        # F-06: newest-mtime with name tie-break — the same rule as
        # report.find_trace, so both commands agree on "newest".
        state_path = paths.newest(candidates)
        print(f"using newest state file: {state_path}")

    try:
        with open(state_path, encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: cannot read {state_path}: {exc}", file=sys.stderr)
        return 2
    if not isinstance(state, dict):
        print(f"error: {state_path}: not a tracepoint-state file", file=sys.stderr)
        return 2

    failures = restore_state(state, SYSFS_ROOT)
    if failures:
        print(f"ERROR: restore from {state_path} failed:", file=sys.stderr)
        for f in failures:
            print(f"  {f}", file=sys.stderr)
        return 3
    print(f"tracepoint state restored from {state_path}")
    return 0
