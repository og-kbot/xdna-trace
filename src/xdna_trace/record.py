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

Signal handling: the handler does not raise out of subprocess
internals. It sets a flag and forwards the signal to the active child
(workload or trace-cmd); the main loop checks the flag at well-defined
checkpoints and unwinds through the same finally-restore path as every
other exit. On the FIRST SIGINT/SIGTERM/SIGHUP/SIGQUIT during capture,
tracing is stopped promptly, the trace buffer is extracted into a
private root-owned staging directory and installed into the pre-created
final .dat fd (partial evidence, not a complete export), report/parse/
JSON export are skipped, tracepoint state is restored, and the process
exits 128+signum. A SECOND signal while unwinding skips extraction too,
best-effort stops/resets trace-cmd, restores tracepoint state, kills a
hung active child, and exits promptly with the original 128+signum.

Trace-cmd trust: trace-cmd is resolved from a fixed list of system
paths (/usr/bin, /bin, /usr/sbin, /sbin), never the caller's PATH, and
must be a root-owned regular executable that is not group/world
writable. Tests may inject a path via the module-level TRACE_CMD attr.

Output safety: final artifacts are created relative to a retained
output directory fd with O_NOFOLLOW|O_CREAT|O_EXCL. The final .dat fd
stays open across the capture; trace-cmd extract/report never receive a
path inside the user-controlled output directory. Extraction happens in
a fresh root-owned mode-0700 staging directory, the staging file is
verified regular, and its bytes are copied into the final .dat fd.

Tracepoint enable state (the subsystem `enable` file AND every
per-event `enable`) is saved to `P.tracepoint-state.txt` BEFORE
enabling anything and restored in a `finally` — on success, workload
failure, signal interrupt, and trace-cmd failure. Restoration order
matters: per-event files are written FIRST, the subsystem aggregate
LAST, and a saved "X" (mixed) subsystem value is never written (sysfs
accepts only 0/1; the per-event writes reproduce the mixed state). If
restore fails, the state file path is printed loudly so the operator
can restore manually — or run `xdna-trace recover`.

Exit codes:
    0       success
    2       usage error, no root, drift, or untrusted trace-cmd
    3       trace-cmd failure (incl. state restore failure)
    4       export parsed zero amdxdna events (no NPU activity)
    130     interrupted by SIGINT (128+signum)
    143     interrupted by SIGTERM (128+signum)
    128+N   interrupted by another handled signal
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
import tempfile
import time
from datetime import datetime

from . import doctor, jsonio, parse, paths, power, tracepoints
from .spans import sample_clock
from .tracepoints import SUBSYSTEM
from xdna_trace import __version__ as _TOOL_VERSION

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


_SYSFS_ROOT_FROM_ENV = paths.import_seam_value("XDNA_TRACE_SYSFS_ROOT")
SYSFS_ROOT = _record_sysfs_root()

# Single-writer lock for global, destructive ftrace state. Two
# concurrent records (or record vs perf/bpftrace fiddling with
# tracefs) interleave save/enable/restore and trace-cmd reset.
_LOCK_PATH_FROM_ENV = paths.import_seam_value("XDNA_TRACE_LOCK_PATH")
LOCK_PATH = _record_lock_path()


def _refresh_for_root(euid=None):
    """Revoke import-time env-seam paths before any privileged entry.

    A library caller can import these modules as non-root (honoring the
    test seams) and later call record/recover/doctor with euid 0. Every
    privileged entry point calls this guard; explicit test monkeypatches
    of the module attributes are preserved (they differ from the import
    seam value).
    """
    global SYSFS_ROOT, LOCK_PATH
    SYSFS_ROOT = paths.force_root_default(
        SYSFS_ROOT, _SYSFS_ROOT_FROM_ENV, DEFAULT_SYSFS_ROOT, euid,
        env_name="XDNA_TRACE_SYSFS_ROOT",
    )
    LOCK_PATH = paths.force_root_default(
        LOCK_PATH, _LOCK_PATH_FROM_ENV, DEFAULT_LOCK_PATH, euid,
        env_name="XDNA_TRACE_LOCK_PATH",
    )
    tracepoints._refresh_for_root(euid)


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
# Fixed system locations only — never the caller's PATH. Tests may
# inject a path via TRACE_CMD or a candidate tuple via TRACE_CMD_PATHS.
TRACE_CMD_PATHS = (
    "/usr/bin/trace-cmd",
    "/bin/trace-cmd",
    "/usr/sbin/trace-cmd",
    "/sbin/trace-cmd",
)
TRACE_CMD = _TRACE_CMD_NAME  # resolved absolute path; reset after each run


def _validate_trace_cmd(path):
    """Return None if path is a trusted root-owned executable, else error."""
    if not os.path.isabs(path):
        return f"{path}: not an absolute path"
    try:
        st = os.lstat(path)
    except OSError as exc:
        return f"{path}: {exc.strerror or exc}"
    if stat.S_ISLNK(st.st_mode):
        return f"{path}: symlink not allowed"
    if not stat.S_ISREG(st.st_mode):
        return f"{path}: not a regular file"
    if st.st_uid != 0:
        return f"{path}: not owned by root (uid {st.st_uid})"
    if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        return f"{path}: group/world writable"
    if not (st.st_mode & stat.S_IXUSR):
        return f"{path}: not executable by owner"
    parent = os.path.dirname(os.path.realpath(path))
    try:
        pst = os.stat(parent)
    except OSError as exc:
        return f"{path}: parent {parent}: {exc.strerror or exc}"
    if not stat.S_ISDIR(pst.st_mode):
        return f"{path}: parent {parent} is not a directory"
    if pst.st_uid != 0:
        return (
            f"{path}: parent directory {parent} is not owned by root "
            f"(uid {pst.st_uid})"
        )
    if pst.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        return (
            f"{path}: parent directory {parent} is group/world writable"
        )
    return None


def _find_trace_cmd():
    """Resolve trace-cmd to a trusted absolute path.

    Returns (path, None) or (None, error_message). An explicit module
    attribute injection (TRACE_CMD != default name) is validated like
    any other candidate and never falls back to PATH.
    """
    injected = TRACE_CMD if TRACE_CMD not in (None, "", _TRACE_CMD_NAME) else None
    candidates = (injected,) if injected else tuple(TRACE_CMD_PATHS)
    if not candidates:
        return None, "no trusted trace-cmd candidate paths configured"
    errors = []
    for path in candidates:
        err = _validate_trace_cmd(path)
        if err is None:
            return path, None
        errors.append(err)
    return None, "no trusted trace-cmd found: " + "; ".join(errors)


def _require_trace_cmd():
    """Fail with a one-line error when trace-cmd is absent/untrusted.

    Checked BEFORE any state is touched: recover in particular must
    never die with a raw traceback mid-run — it is the rescue tool.
    """
    global TRACE_CMD
    resolved, err = _find_trace_cmd()
    if resolved is None:
        print(
            f"error: {err} — install trace-cmd >= 3.4 in /usr/bin",
            file=sys.stderr,
        )
        return False
    TRACE_CMD = resolved
    return True


STATE_SUFFIX = ".tracepoint-state.txt"
DAT_SUFFIX = ".dat"
JSON_SUFFIX = ".json"

# Signal state: set by the handler, read at checkpoints. Never raise
# from the handler itself (an exception mid-subprocess.run orphans
# the child and can wedge trace-cmd ring-buffer state).
_interrupted_sig = None
_interrupt_count = 0
_abort_requested = False
_active_child = None
STAGING_ROOT = "/tmp"
MAX_STATE_BYTES = 1024 * 1024


def _is_abort_requested():
    return _abort_requested or _interrupt_count >= 2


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


def build_capture_frame(events_enabled, sampler_on, trace_cmd_path):
    """The record-time frame block (DESIGN.md §FRAME): the fixed facts
    of this capture. Written verbatim into the trace JSON; report
    renders it unchanged and attaches derived clock stats. Best-effort
    fields are null when the platform does not expose them — never
    guessed. No hostname, no username (README privacy posture; a test
    asserts the absence)."""
    frame = {
        "frame_version": 1,
        "tool_version": _TOOL_VERSION,
        "kernel": os.uname().release,
        "trace_cmd": None,
        "accel_device": None,
        "pci_id": None,
        "fw_version": None,
        "tracepoints_enabled": sorted(events_enabled),
        "power_sampling": {
            "interval_ms": int(power.INTERVAL_S * 1000),
            "present": bool(sampler_on),
        },
    }
    try:
        ver = doctor._trace_cmd_version(trace_cmd_path)
        if ver is not None:
            frame["trace_cmd"] = ".".join(str(p) for p in ver)
    except (OSError, ValueError):
        pass
    dev = doctor._find_accel_dev()
    if dev:
        frame["accel_device"] = dev
        # sysfs twin of the device node: <vendor>:<device> and the
        # driver's fw_version file when present. Bounded reads: these
        # are one-line sysfs attributes, but never trust /sys blindly.
        try:
            dev_name = os.path.basename(dev)  # accel0
            sroot = os.path.join("/sys/class/accel", dev_name, "device")
            ven = open(os.path.join(sroot, "vendor")).read(32).strip()
            dev_id = open(os.path.join(sroot, "device")).read(32).strip()
            if (re.fullmatch(r"0x[0-9a-fA-F]+", ven)
                    and re.fullmatch(r"0x[0-9a-fA-F]+", dev_id)):
                frame["pci_id"] = f"{ven}:{dev_id}"
        except OSError:
            pass
        try:
            fw = open(os.path.join(
                "/sys/class/accel", dev_name, "device", "fw_version"
            )).read(256).strip()
            frame["fw_version"] = fw or None
        except OSError:
            pass
    return frame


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
    diagnosable ("exited 1" alone tells the operator nothing). OSError
    from Popen is converted to TraceCmdError so callers unwind cleanly.
    """
    global _active_child
    try:
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.PIPE,
            text=True,
        )
    except OSError as exc:
        raise TraceCmdError(f"cannot execute {' '.join(argv)}: {exc}") from None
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
    this fd, never by path string. Creation is determined atomically:
    only a successful os.mkdir of the leaf counts as record-created;
    FileExistsError means it was pre-existing (or won a race) and is
    never chowned. The leaf is opened O_DIRECTORY|O_NOFOLLOW so a
    symlink planted at the output path is refused instead of followed.
    Returns (dir_fd, created, stat).
    """
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
    created = False
    created_st = None
    try:
        os.mkdir(out_dir)
        created = True
    except FileExistsError:
        created = False
    except FileNotFoundError:
        # Missing parent(s): create the parent chain, then still decide
        # creation of the leaf with one atomic mkdir.
        parent = os.path.dirname(os.path.abspath(out_dir))
        os.makedirs(parent, exist_ok=True)
        try:
            os.mkdir(out_dir)
            created = True
        except FileExistsError:
            created = False
    if created:
        created_st = os.lstat(out_dir)
    dir_fd = os.open(out_dir, flags)
    try:
        st = os.fstat(dir_fd)
        if not stat.S_ISDIR(st.st_mode):
            raise NotADirectoryError(out_dir)
        if created_st is not None and (
            (st.st_dev, st.st_ino) != (created_st.st_dev, created_st.st_ino)
        ):
            raise OSError(
                f"output directory {out_dir} changed while opening"
            )
    except BaseException:
        os.close(dir_fd)
        raise
    return dir_fd, created, st


class SudoEnvError(ValueError):
    """Malformed/partial sudo environment; refuse rather than run as root."""


def _ascii_digits(value):
    return isinstance(value, str) and value.isascii() and value.isdigit()


_MAX_SUDO_ID = 0xFFFFFFFF - 1  # ids below (uid_t)-1 are usable
_MAX_ID_DIGITS = len(str(_MAX_SUDO_ID))


def _parse_sudo_id(value, name):
    """Parse one sudo id strictly (length-capped, range-checked)."""
    if not _ascii_digits(value) or len(value) > _MAX_ID_DIGITS:
        raise SudoEnvError(
            f"malformed sudo environment: {name} must be a valid "
            "non-negative integer in range"
        )
    try:
        parsed = int(value)
    except (ValueError, OverflowError) as exc:
        # e.g. Python's int digit limit; fail closed as a clean exit 2.
        raise SudoEnvError(
            f"malformed sudo environment: {name} is not a valid integer"
        ) from exc
    if parsed == 0:
        raise SudoEnvError(
            f"malformed sudo environment: {name} must not be 0"
        )
    if parsed > _MAX_SUDO_ID:
        raise SudoEnvError(
            f"malformed sudo environment: {name} out of range "
            f"(must be < {0xFFFFFFFF})"
        )
    return parsed


def _sudo_ids_strict():
    """(uid, gid) for the invoking sudo user, (None, None) on a root console.

    Fail closed: once either SUDO_UID or SUDO_GID is present, BOTH must
    be present, positive ASCII integers below (uid_t)-1 (no 0 uid or
    gid, no reserved 0xFFFFFFFF, no huge strings that trip int limits).
    Any malformed/partial environment raises SudoEnvError; the caller
    must refuse the capture before touching tracefs or launching the
    workload.
    """
    if os.geteuid() != 0:
        return None, None
    uid_present = "SUDO_UID" in os.environ
    gid_present = "SUDO_GID" in os.environ
    if not uid_present and not gid_present:
        return None, None
    if not uid_present or not gid_present:
        missing = "SUDO_GID" if uid_present else "SUDO_UID"
        raise SudoEnvError(
            f"incomplete sudo environment: {missing} is missing; "
            "refusing to run the workload or chown outputs to an "
            "ambiguous user"
        )
    uid = _parse_sudo_id(os.environ.get("SUDO_UID", ""), "SUDO_UID")
    gid = _parse_sudo_id(os.environ.get("SUDO_GID", ""), "SUDO_GID")
    return uid, gid


def _sudo_owner_ids():
    """(uid, gid) to chown output artifacts to under sudo, or None.

    Raises SudoEnvError on a partial/malformed sudo environment rather
    than silently disabling ownership handling.
    """
    uid, gid = _sudo_ids_strict()
    if uid is None:
        return None
    return uid, gid


def _fchown_fd(fd, owner):
    """Best-effort fchown while fd is open; ownership is convenience.

    Returns True when the fd now has the requested owner (or no owner
    was requested), False when the chown attempt failed.
    """
    if owner is None:
        return True
    try:
        os.fchown(fd, owner[0], owner[1])
    except OSError:
        return False
    return True


def _create_artifact_fd(dir_fd, name):
    """Create a new artifact relative to dir_fd, refusing symlinks and
    overwrites (O_NOFOLLOW|O_CREAT|O_EXCL).

    The mode is pinned explicitly with fchmod on the created fd so
    artifact permissions are stable regardless of the caller's umask
    (record never mutates the process umask)."""
    fd = os.open(name, _ARTIFACT_OPEN_FLAGS, 0o644, dir_fd=dir_fd)
    try:
        os.fchmod(fd, 0o644)
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.unlink(name, dir_fd=dir_fd)
        except OSError:
            pass
        raise
    return fd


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
        try:
            os.unlink(name, dir_fd=dir_fd)
        except OSError:
            pass
        raise


def _validate_staging_root(root=None):
    """Verify the staging parent is a root-owned sticky directory."""
    root = STAGING_ROOT if root is None else root
    if not os.path.isabs(root):
        raise OSError(f"staging root {root} is not an absolute path")
    try:
        st = os.lstat(root)
    except OSError as exc:
        raise OSError(f"staging root {root}: {exc.strerror or exc}") from None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise OSError(f"staging root {root} is not a directory")
    if st.st_uid != 0:
        raise OSError(
            f"staging root {root} is not owned by root (uid {st.st_uid})"
        )
    if not (st.st_mode & stat.S_ISVTX):
        raise OSError(f"staging root {root} is not sticky")
    return st


def _create_staging_dir():
    """Fresh root-owned private staging dir for trace-cmd extract/report.

    The fixed STAGING_ROOT (/tmp) must be a root-owned sticky directory
    (checked before use); the private dir is created with mode 0700 so
    trace-cmd never receives a path inside the user's output directory.
    Cleaned up by the caller in a finally block.
    """
    _validate_staging_root()
    path = tempfile.mkdtemp(prefix="xdna-trace-stage-", dir=STAGING_ROOT)
    try:
        os.chmod(path, 0o700)
        st = os.lstat(path)
        if not stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode):
            raise OSError(f"staging path {path} is not a directory")
    except BaseException:
        shutil.rmtree(path, ignore_errors=True)
        raise
    staging_dat = os.path.join(path, "trace.dat")
    return path, staging_dat


def _verify_regular_file(path, desc):
    try:
        st = os.lstat(path)
    except OSError as exc:
        raise TraceCmdError(f"{desc} {path}: {exc}") from None
    if not stat.S_ISREG(st.st_mode):
        raise TraceCmdError(f"{desc} {path} is not a regular file")
    return st


def _verify_final_dat(dir_fd, dat_name, dat_fd):
    fst = os.fstat(dat_fd)
    try:
        est = os.stat(dat_name, dir_fd=dir_fd, follow_symlinks=False)
    except OSError as exc:
        raise TraceCmdError(
            f"{dat_name} disappeared during the capture: {exc}"
        ) from None
    if (not stat.S_ISREG(est.st_mode)
            or (est.st_dev, est.st_ino) != (fst.st_dev, fst.st_ino)):
        raise TraceCmdError(
            f"{dat_name} was replaced while the capture ran "
            "(possible symlink attack); refusing to write over "
            "the replacement — the trace events are still in "
            "the buffer but cannot be extracted safely"
        )


class _InstallAborted(TraceCmdError):
    """Second signal arrived while copying staging .dat into final fd."""


def _unlink_dat_if_ours(dir_fd, dat_name, dat_fd):
    """Unlink dat_name only when it still names dat_fd's inode."""
    try:
        fst = os.fstat(dat_fd)
        est = os.stat(dat_name, dir_fd=dir_fd, follow_symlinks=False)
        if (est.st_dev, est.st_ino) == (fst.st_dev, fst.st_ino):
            os.unlink(dat_name, dir_fd=dir_fd)
    except OSError:
        pass


def _install_staging_dat(staging_dat, dir_fd, dat_fd, dat_name):
    """Copy the verified staging .dat into the pre-created final fd.

    Checks the abort flag before and during the copy loop; a second
    signal aborts install promptly and unlinks the partial final
    artifact (only if the entry still names our inode).
    """
    if _is_abort_requested():
        _unlink_dat_if_ours(dir_fd, dat_name, dat_fd)
        raise _InstallAborted("interrupted during trace install")
    sfd = os.open(staging_dat, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        sst = os.fstat(sfd)
        if not stat.S_ISREG(sst.st_mode):
            raise TraceCmdError(
                f"extracted trace {staging_dat} is not a regular file"
            )
        _verify_final_dat(dir_fd, dat_name, dat_fd)
        if _is_abort_requested():
            _unlink_dat_if_ours(dir_fd, dat_name, dat_fd)
            raise _InstallAborted("interrupted during trace install")
        os.ftruncate(dat_fd, 0)
        os.lseek(dat_fd, 0, os.SEEK_SET)
        while True:
            if _is_abort_requested():
                _unlink_dat_if_ours(dir_fd, dat_name, dat_fd)
                raise _InstallAborted("interrupted during trace install")
            chunk = os.read(sfd, 65536)
            if not chunk:
                break
            view = memoryview(chunk)
            while view:
                if _is_abort_requested():
                    _unlink_dat_if_ours(dir_fd, dat_name, dat_fd)
                    raise _InstallAborted("interrupted during trace install")
                n = os.write(dat_fd, view)
                view = view[n:]
        if _is_abort_requested():
            _unlink_dat_if_ours(dir_fd, dat_name, dat_fd)
            raise _InstallAborted("interrupted during trace install")
        _verify_final_dat(dir_fd, dat_name, dat_fd)
    finally:
        os.close(sfd)


def _write_json_artifact(dir_fd, json_name, trace, owner):
    """Serialize first, then write atomically-ish to a new dir_fd artifact.

    A failure mid-write unlinks the partial file so no half-written JSON
    is ever left behind.
    """
    data = jsonio.dumps_strict(trace, separators=(",", ":")).encode("utf-8")
    fd = _create_artifact_fd(dir_fd, json_name)
    try:
        _fchown_fd(fd, owner)
        view = memoryview(data)
        while view:
            n = os.write(fd, view)
            view = view[n:]
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.unlink(json_name, dir_fd=dir_fd)
        except OSError:
            pass
        raise
    else:
        os.close(fd)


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

    Returns (None, None) for a root console (no SUDO_UID/SUDO_GID at
    all); raises SudoEnvError on any partial/malformed/invalid sudo
    environment. Never falls back to running the workload as root on a
    malformed sudo environment. The tracer itself stays root; the
    user's workload command does not run as root. Supplementary groups
    are always dropped (extra_groups=[]).
    """
    uid, gid = _sudo_ids_strict()
    if uid is None:
        return None, None
    return uid, gid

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
        # The workload inherits the invoking environment's umask; record
        # never mutates the process umask (artifact modes are pinned by
        # fchmod on the created fd instead).
        proc = subprocess.Popen(
            cmd, env=env,
            user=uid, group=gid,
            extra_groups=[] if uid is not None else None,
        )
        _active_child = proc
        try:
            while True:
                rc = proc.poll()
                if rc is not None:
                    return rc
                if _is_abort_requested():
                    # Escalation: do not let a signal-ignoring workload
                    # block root cleanup indefinitely.
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    try:
                        return proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        return -getattr(signal, "SIGKILL", 9)
                time.sleep(0.05)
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
        # orphans the child (review v0.3.1 finding). Second signal sets
        # the abort flag and kills the active child (fast escalation).
        global _interrupted_sig, _interrupt_count, _abort_requested
        if _interrupted_sig is None:
            _interrupted_sig = signum
            _interrupt_count = 1
        else:
            _interrupt_count += 1
            if _interrupt_count >= 2:
                _abort_requested = True
        child = _active_child
        if child is not None:
            try:
                if _is_abort_requested():
                    kill = getattr(child, "kill", None)
                    if kill is not None:
                        kill()
                    else:
                        child.send_signal(signum)
                else:
                    child.send_signal(signum)
            except (ProcessLookupError, ValueError, OSError):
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
    global TRACE_CMD
    _refresh_for_root()
    try:
        return _record_main(args)
    except Exception as exc:
        print(
            f"error: record failed: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 3
    finally:
        # Do not carry a resolved/injected trace-cmd path into the next
        # in-process run; tests inject via TRACE_CMD per run.
        TRACE_CMD = _TRACE_CMD_NAME


def _record_main(args):
    global _interrupted_sig, _interrupt_count, _abort_requested, _active_child
    _interrupted_sig = None
    _interrupt_count = 0
    _abort_requested = False
    _active_child = None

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
    try:
        sudo_ids = _sudo_ids_strict()
    except SudoEnvError as exc:
        print(f"error: refusing capture: {exc}", file=sys.stderr)
        return 2
    if not _require_trace_cmd():
        return 2
    # Install handlers before any artifact/state file is created so a
    # signal during pre-capture setup still unwinds through cleanup and
    # cannot leave a stray root-owned state snapshot behind.
    _install_signal_handlers()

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
    dir_fd = None
    state = None
    state_created = False
    dat_created = False
    dat_fd = None
    dat_stat = None
    staging_dir = None
    staging_dat = None
    capture_started = False
    extract_ok = False
    dat_installed = False
    json_created = False
    partial_notice = False
    exit_code = 0
    started = False
    trace_started = False
    trace_stopped = False
    reset_done = False
    workload_rc = None
    marker_fh = None
    clock = None
    sampler = power.PowerSampler()
    sampler_started = False
    artifact_owner = None

    try:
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
            return 2
        try:
            dir_fd, out_dir_created, dir_stat = _open_output_dir(out_dir)
        except OSError as exc:
            print(f"error: cannot open output directory {out_dir}: {exc}",
                  file=sys.stderr)
            return 2

        chown_owner = None if sudo_ids == (None, None) else sudo_ids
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
            known_formats, unknown_events = tracepoints.probe(SYSFS_ROOT)
        except tracepoints.TracepointDrift as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        except OSError as exc:
            print(f"error: cannot probe tracepoints under {SYSFS_ROOT}: {exc}",
                  file=sys.stderr)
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

        if _interrupted_sig is not None:
            print(
                f"warning: interrupted by signal {_interrupted_sig} "
                "before capture started; no trace was taken",
                file=sys.stderr,
            )
            return 128 + _interrupted_sig

        # Save state BEFORE enabling anything.
        try:
            state = save_state(SYSFS_ROOT)
        except OSError as exc:
            print(
                f"error: cannot read tracepoint state under {SYSFS_ROOT}: {exc}",
                file=sys.stderr,
            )
            return 2
        if _interrupted_sig is not None:
            print(
                f"warning: interrupted by signal {_interrupted_sig} "
                "before capture started; no trace was taken",
                file=sys.stderr,
            )
            return 128 + _interrupted_sig
        try:
            state_fh = _open_artifact(dir_fd, state_name, artifact_owner)
            state_created = True
            with state_fh:
                jsonio.dump_strict(
                    state, state_fh, indent=1, sort_keys=True
                )
        except OSError as exc:
            print(f"error: cannot write {state_path}: {exc}", file=sys.stderr)
            return 2
        if _interrupted_sig is not None:
            print(
                f"warning: interrupted by signal {_interrupted_sig} "
                "before capture started; no trace was taken",
                file=sys.stderr,
            )
            return 128 + _interrupted_sig

        # Pre-create the final .dat relative to dir_fd and keep the fd
        # open across the capture. trace-cmd never writes to this path;
        # it extracts into a root-private staging dir and we copy bytes
        # into this fd, then verify the directory entry still points at
        # the same inode.
        try:
            dat_fd = _create_artifact_fd(dir_fd, dat_name)
            dat_created = True
            dat_stat = os.fstat(dat_fd)
            _fchown_fd(dat_fd, artifact_owner)
        except OSError as exc:
            print(f"error: cannot create {dat}: {exc}", file=sys.stderr)
            return 2
        if _interrupted_sig is not None:
            print(
                f"warning: interrupted by signal {_interrupted_sig} "
                "before capture started; no trace was taken",
                file=sys.stderr,
            )
            return 128 + _interrupted_sig

        try:
            # sample the clock pair BEFORE tracing starts so
            # the realtime<->monotonic offset covers the whole capture.
            clock = sample_clock()
            capture_started = True
            trace_started = True
            _run([TRACE_CMD, "start", "-e", SUBSYSTEM])
            started = True
            # v0.6.0 overlay: sample power/clock alongside the trace; the
            # sidecar is written in the finally with the FINAL clock dict
            # (drift calibration happens after extraction).
            if _interrupted_sig is None:
                sampler.start()
                sampler_started = True
                # Calibrate: the ftrace clock ([local] sched_clock) can drift
                # from CLOCK_MONOTONIC, so bracket the capture with
                # trace_marker events whose wall/mono we know exactly.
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
            if _interrupted_sig is None:
                workload_rc = _run_workload(cmd, args.duration)
            else:
                workload_rc = -_interrupted_sig

            if marker_fh is not None:
                try:
                    marker_fh.write(
                        f"XDNA-TRACE-MARK wall={time.time_ns()} "
                        f"mono={time.monotonic_ns()}\n"
                    )
                    marker_fh.flush()
                except OSError:
                    pass

            if _interrupted_sig is not None:
                # First signal preserves partial evidence in the final
                # .dat; escalation (second signal) skips extraction too.
                if _is_abort_requested():
                    exit_code = 128 + _interrupted_sig
                else:
                    if started:
                        try:
                            _run([TRACE_CMD, "stop"])
                            started = False
                            trace_stopped = True
                        except TraceCmdError as exc:
                            print(f"error: {exc}", file=sys.stderr)
                    if trace_stopped:
                        try:
                            staging_dir, staging_dat = _create_staging_dir()
                            _run([TRACE_CMD, "extract", "-o", staging_dat])
                            _verify_regular_file(staging_dat, "extracted trace")
                            extract_ok = True
                            try:
                                _run([TRACE_CMD, "reset"])
                                reset_done = True
                            except TraceCmdError as exc:
                                print(
                                    "warning: trace-cmd reset failed during "
                                    f"interrupt cleanup: {exc}",
                                    file=sys.stderr,
                                )
                            _install_staging_dat(
                                staging_dat, dir_fd, dat_fd, dat_name
                            )
                            dat_installed = True
                            print(
                                f"warning: interrupted by signal "
                                f"{_interrupted_sig}: partial trace saved to "
                                f"{dat} — not a complete export "
                                "(trace-cmd report/JSON export skipped)",
                                file=sys.stderr,
                            )
                            partial_notice = True
                        except (TraceCmdError, OSError) as exc:
                            print(
                                "error: cannot extract partial trace after "
                                f"interrupt: {exc}",
                                file=sys.stderr,
                            )
                    exit_code = 128 + _interrupted_sig
            else:
                _run([TRACE_CMD, "stop"])
                started = False
                trace_stopped = True
                _verify_final_dat(dir_fd, dat_name, dat_fd)
                staging_dir, staging_dat = _create_staging_dir()
                _run([TRACE_CMD, "extract", "-o", staging_dat])
                _verify_regular_file(staging_dat, "extracted trace")
                extract_ok = True
                # NB: trace-cmd 3.4.0's `reset` takes no -e; bare reset
                # disables tracing+events. True restoration of the prior
                # enable state is done by restore_state() in the finally.
                _run([TRACE_CMD, "reset"])
                reset_done = True
                if _interrupted_sig is not None:
                    # signal arrived during extract/reset: keep evidence,
                    # skip report/parse/JSON.
                    if not _is_abort_requested():
                        _install_staging_dat(
                            staging_dat, dir_fd, dat_fd, dat_name
                        )
                        dat_installed = True
                        print(
                            f"warning: interrupted by signal "
                            f"{_interrupted_sig}: partial trace saved to "
                            f"{dat} — not a complete export "
                            "(trace-cmd report/JSON export skipped)",
                            file=sys.stderr,
                        )
                        partial_notice = True
                    exit_code = 128 + _interrupted_sig
                else:
                    # Report reads the root-private staging copy, never a
                    # path in the user-controlled output directory.
                    proc_out = _run(
                        [TRACE_CMD, "report", staging_dat], capture=True
                    )
                    if not _is_abort_requested():
                        _install_staging_dat(
                            staging_dat, dir_fd, dat_fd, dat_name
                        )
                        dat_installed = True
                    if _interrupted_sig is not None:
                        if not partial_notice and not _is_abort_requested():
                            print(
                                f"warning: interrupted by signal "
                                f"{_interrupted_sig}: partial trace saved to "
                                f"{dat} — not a complete export "
                                "(trace-cmd report/JSON export skipped)",
                                file=sys.stderr,
                            )
                            partial_notice = True
                        exit_code = 128 + _interrupted_sig
                    elif _is_abort_requested():
                        exit_code = 3
                    else:
                        trace, stats = parse.parse_report(
                            proc_out.splitlines()
                        )
                        cal = stats.get("clock_marker")
                        if cal:
                            # wall = ft_ts + offset; consumers derive
                            # mono = wall - (realtime - monotonic) = ft_ts
                            # exactly, even when ftrace clock drifts.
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
                                    "warning: only one calibration marker "
                                    "survived — clock offset uses the sampled "
                                    "clock pair",
                                    file=sys.stderr,
                                )
                        trace["clock"] = clock
                        # F-01: journal timestamps are naive local time;
                        # embed capture host UTC offset AND zone identity.
                        local = time.localtime(clock["realtime_ns"] / 1e9)
                        trace["clock"]["journal_tz_offset_s"] = local.tm_gmtoff
                        trace["clock"]["journal_tz_name"] = list(time.tzname)
                        # frame (DESIGN.md §FRAME): fixed capture facts, written
                        # verbatim — known events + unknown (newer-kernel)
                        # events are exactly what `-e amdxdna` enabled.
                        trace["frame"] = build_capture_frame(
                            list(known_formats) + list(unknown_events),
                            sampler_started,
                            TRACE_CMD,
                        )
                        if _interrupted_sig is not None:
                            exit_code = 128 + _interrupted_sig
                        else:
                            try:
                                _write_json_artifact(
                                    dir_fd, json_name, trace, artifact_owner
                                )
                            except OSError as exc:
                                raise TraceCmdError(
                                    f"cannot write {json_path} (file appeared "
                                    f"or was replaced while the capture ran): "
                                    f"{exc}"
                                ) from None
                            json_created = True
                            if _interrupted_sig is not None:
                                try:
                                    os.unlink(json_name, dir_fd=dir_fd)
                                except OSError:
                                    pass
                                json_created = False
                                exit_code = 128 + _interrupted_sig
                            else:
                                print(
                                    f"trace: {json_path} "
                                    f"({stats['exported']} events, "
                                    f"{stats.get('job_bars', 0)} job bars)"
                                )
                                if stats["exported"] == 0:
                                    print(
                                        "warning: zero amdxdna events in the "
                                        "export — the workload had no NPU "
                                        "activity. If your workload should "
                                        "have used the NPU, check that it "
                                        "actually succeeded: where its output "
                                        "landed depends on how it was invoked "
                                        "(with curl -o FILE, e.g. the HTTP "
                                        "error body is in FILE, not on your "
                                        "terminal)",
                                        file=sys.stderr,
                                    )
                                    exit_code = 4
                                elif workload_rc != 0:
                                    # killed by signal N -> wait rc -N;
                                    # shell convention is 128+N.
                                    if workload_rc < 0:
                                        workload_rc = 128 - workload_rc
                                    exit_code = workload_rc
        except TraceCmdError as exc:
            print(f"error: {exc}", file=sys.stderr)
            exit_code = 3
        except OSError as exc:
            print(f"error: {exc}", file=sys.stderr)
            exit_code = 3
        except Exception as exc:
            print(
                f"error: unexpected failure: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            exit_code = 3
        finally:
            if sampler_started:
                sampler.stop()
            if started and not trace_stopped:
                try:
                    _run([TRACE_CMD, "stop"])
                    started = False
                    trace_stopped = True
                except (TraceCmdError, OSError):
                    pass
            if trace_started and not reset_done:
                try:
                    _run([TRACE_CMD, "reset"])
                    reset_done = True
                except (TraceCmdError, OSError):
                    pass
            failures = restore_state(state, SYSFS_ROOT) if state is not None else []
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
            elif (state_created and not json_created
                  and exit_code == 3 and not _interrupted_sig):
                # Failure after successful restore: the state snapshot is
                # no longer needed; remove it so no root-owned partial
                # artifact is left in a user directory.
                try:
                    os.unlink(state_name, dir_fd=dir_fd)
                except OSError:
                    pass
            # Preserve extracted evidence even if report/parse failed.
            if (extract_ok and not dat_installed
                    and not _is_abort_requested()):
                try:
                    _install_staging_dat(
                        staging_dat, dir_fd, dat_fd, dat_name
                    )
                    dat_installed = True
                except (TraceCmdError, OSError) as exc:
                    print(
                        f"error: cannot preserve extracted trace: {exc}",
                        file=sys.stderr,
                    )
                    if exit_code in (0, 4):
                        exit_code = 3
            if (_interrupted_sig is not None and not partial_notice
                    and not json_created and dat_installed):
                print(
                    f"warning: interrupted by signal {_interrupted_sig}: "
                    f"partial trace saved to {dat} — not a complete export "
                    "(trace-cmd report/JSON export skipped)",
                    file=sys.stderr,
                )
                partial_notice = True
            # v0.6.0: power sidecar — written with the final clock dict;
            # on early failure (before tracing started) there are no
            # samples, so the file is only written when sampling began.
            if sampler_started and not _is_abort_requested():
                try:
                    with _open_artifact(
                        dir_fd, power_name, artifact_owner
                    ) as fh:
                        n_ok, n_err = sampler.write_sidecar(fh, clock)
                    if n_err:
                        print(
                            f"warning: {n_err} power sample(s) failed "
                            "(recorded in the sidecar)",
                            file=sys.stderr,
                        )
                    if not n_ok:
                        os.unlink(power_name, dir_fd=dir_fd)
                except Exception as exc:
                    # Never leave a partial root-owned sidecar behind.
                    try:
                        os.unlink(power_name, dir_fd=dir_fd)
                    except OSError:
                        pass
                    print(f"warning: cannot write {power_path}: {exc} — "
                          "energy figures will be unavailable",
                          file=sys.stderr)
            if marker_fh is not None:
                try:
                    marker_fh.close()
                except OSError:
                    pass
            if dat_created and not dat_installed and not json_created:
                if _interrupted_sig is not None or exit_code == 3:
                    # Remove our empty pre-created .dat only if entry is
                    # still our inode and nothing was installed.
                    try:
                        fst = os.fstat(dat_fd)
                        est = os.stat(dat_name, dir_fd=dir_fd,
                                      follow_symlinks=False)
                        if ((est.st_dev, est.st_ino)
                                == (fst.st_dev, fst.st_ino)
                                and fst.st_size == 0):
                            os.unlink(dat_name, dir_fd=dir_fd)
                    except OSError:
                        pass

        if _interrupted_sig is not None and exit_code in (0, 3, 4):
            exit_code = 128 + _interrupted_sig
        return exit_code
    finally:
        if staging_dir is not None:
            shutil.rmtree(staging_dir, ignore_errors=True)
        if dir_fd is not None and not capture_started:
            # Early-return cleanup: nothing was captured, so remove any
            # root-owned partial artifacts we created (state and/or dat).
            if dat_created and dat_fd is not None:
                try:
                    os.unlink(dat_name, dir_fd=dir_fd)
                except OSError:
                    pass
            if state_created:
                try:
                    os.unlink(state_name, dir_fd=dir_fd)
                except OSError:
                    pass
        if marker_fh is not None:
            try:
                marker_fh.close()
            except OSError:
                pass
        if dir_fd is not None and artifact_owner is not None:
            # Final ownership safety net: no root-owned artifact may
            # remain in a user-owned output directory. Chown via an
            # open no-follow fd; if an artifact is still root-owned
            # after the attempt, unlink it rather than leak it.
            for name in (state_name, dat_name, json_name, power_name):
                try:
                    st = os.stat(
                        name, dir_fd=dir_fd, follow_symlinks=False
                    )
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                if st.st_uid == artifact_owner[0] and st.st_gid == artifact_owner[1]:
                    continue
                try:
                    afd = os.open(
                        name,
                        os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
                        dir_fd=dir_fd,
                    )
                except OSError:
                    continue
                try:
                    if not _fchown_fd(afd, artifact_owner):
                        print(
                            f"warning: cannot chown {name} to uid "
                            f"{artifact_owner[0]}:{artifact_owner[1]}; "
                            "leaving it root-owned rather than deleting "
                            "valid output evidence",
                            file=sys.stderr,
                        )
                finally:
                    try:
                        os.close(afd)
                    except OSError:
                        pass
        if dat_fd is not None:
            try:
                os.close(dat_fd)
            except OSError:
                pass
        if dir_fd is not None:
            try:
                os.close(dir_fd)
            except OSError:
                pass
        if lock_fh is not None:
            try:
                lock_fh.close()
            except OSError:
                pass


def _load_state_file(path):
    """Open and parse a state file as untrusted input.

    O_NOFOLLOW + O_NONBLOCK (so a FIFO does not hang), fstat regular-only
    check, 1 MiB cap, then bounded read + JSON parse. Raises OSError or
    ValueError (including JSON/Unicode/Recursion errors) to the caller.
    """
    fd = os.open(
        path,
        os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
    )
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("not a regular file")
        if st.st_size > MAX_STATE_BYTES:
            raise ValueError(
                f"state file too large ({st.st_size} bytes; "
                f"max {MAX_STATE_BYTES})"
            )
        chunks = []
        total = 0
        while True:
            chunk = os.read(
                fd, min(65536, MAX_STATE_BYTES + 1 - total)
            )
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > MAX_STATE_BYTES:
                raise ValueError(
                    f"state file too large (max {MAX_STATE_BYTES} bytes)"
                )
        data = b"".join(chunks)
    finally:
        os.close(fd)
    return jsonio.loads_strict(data.decode("utf-8"))


def _validate_state_schema(state):
    """Return None if state has the expected shape, else an error string."""
    if not isinstance(state, dict):
        return "not a tracepoint-state file"
    events = state.get("events")
    if not isinstance(events, dict):
        return "events must be an object"
    for name, value in events.items():
        if not isinstance(name, str):
            return f"invalid event name {name!r}"
        if value not in ("0", "1"):
            return f"invalid event value for {name!r}: {value!r}"
    subsys = state.get("subsystem")
    if subsys not in ("0", "1", "X"):
        return f"invalid subsystem value {subsys!r}"
    return None


def recover(args):
    global TRACE_CMD
    _refresh_for_root()
    try:
        return _recover(args)
    except Exception as exc:
        print(
            f"error: recover failed: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 3
    finally:
        TRACE_CMD = _TRACE_CMD_NAME


def _recover(args):
    """xdna-trace recover — escape hatch for wedged tracepoint state.

    Restores tracepoint enable state from a saved state file (the
    .tracepoint-state.txt written by every record run), or with
    --reset disables all amdxdna tracepoints outright when no state
    file survives (e.g. after SIGKILL). The state file is untrusted
    input: opened O_NOFOLLOW/O_NONBLOCK, must be a regular file <= 1 MiB,
    and its schema is validated before any sysfs write.
    """
    if os.geteuid() != 0:
        print(
            "error: xdna-trace recover requires root; re-run with sudo",
            file=sys.stderr,
        )
        return 2
    if not _require_trace_cmd():
        return 2

    # F-07: a live capture holds the lock; recover must not silently
    # disable the running capture's tracepoints. --force preserves the
    # deliberate wedged-capture escape; --reset also bypasses a lock-open
    # failure (rescue tool) but still refuses a live held lock without
    # --force.
    lock_fh, lock_err = _acquire_capture_lock()
    try:
        if lock_err is not None:
            if not (args.force or args.reset):
                # B-02: recover is the rescue tool; a lock-open failure
                # (odd permissions, symlink at lock path) must not lock
                # the operator out of the escape hatch.
                print(
                    f"error: {lock_err}. "
                    "Re-run with --force (or --reset) to proceed anyway.",
                    file=sys.stderr,
                )
                return 2
        elif lock_fh is None and not args.force:
            print(
                f"error: a capture appears to be in progress (lock: "
                f"{LOCK_PATH}); recover would disturb its tracepoint "
                "state. Re-run with --force if that capture is dead.",
                file=sys.stderr,
            )
            return 2
        # the lock (when held) is released in the finally: releasing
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
            if state_path is None:
                print(
                    "error: no readable state file found "
                    "(./xdna-trace-*.tracepoint-state.txt); "
                    "use --reset to disable amdxdna tracepoints outright",
                    file=sys.stderr,
                )
                return 2
            print(f"using newest state file: {state_path}")

        try:
            state = _load_state_file(state_path)
        except (
            OSError, ValueError, json.JSONDecodeError,
            UnicodeDecodeError, RecursionError,
        ) as exc:
            print(f"error: cannot read {state_path}: {exc}", file=sys.stderr)
            return 2
        schema_err = _validate_state_schema(state)
        if schema_err is not None:
            print(
                f"error: {state_path}: {schema_err}",
                file=sys.stderr,
            )
            return 2

        failures = restore_state(state, SYSFS_ROOT)
        if failures:
            print(f"ERROR: restore from {state_path} failed:", file=sys.stderr)
            for f in failures:
                print(f"  {f}", file=sys.stderr)
            return 3
        print(f"tracepoint state restored from {state_path}")
        return 0
    finally:
        if lock_fh is not None:
            try:
                lock_fh.close()
            except OSError:
                pass
