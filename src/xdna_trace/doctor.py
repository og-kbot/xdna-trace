"""xdna-trace doctor — pre-flight check for the observability stack.

Answers "can this tool run on this machine" with per-check diagnosis +
fix strings, before the operator runs a privileged capture. Scope
honesty: doctor validates THIS TOOL's prerequisites; it is not an
"NPU health check" and says nothing about other vendors' stacks.

Privilege model: checks verifiable
unprivileged may FAIL; checks that require root (tracefs readability,
lock creation, sensor fd) report warn "cannot verify without sudo"
when run as a normal user — never fail, or doctor would demand sudo
on a perfectly healthy machine and invert the discover-it-first
workflow. record (running as root) re-verifies the privileged checks
at the moment of action; doctor is manual-only by design.

Statuses: ok | warn | fail | unavailable (cause named by an earlier
failure — counted separately from fail so scripting can count real
failures). Verdict: ok | partial (some checks need sudo to confirm) |
blocked (>=1 fail, rc 2).

Sensor probe: one GET_INFO ioctl (QUERY_SENSORS + QUERY_CLOCK_METADATA)
— a PROBE, NOT A BINDING. The struct layouts below are copied from
/usr/include/drm/amdxdna_accel.h as shipped by kernel headers
7.3.7-arch1-1 (uapi stable since 6.14, named here so drift is
diagnosable); a future maintainer must not treat this copy as a
canonical binding for anything beyond availability reporting.
"""
import ctypes
import fcntl
import glob
import os
import re
import subprocess
import sys

from . import paths, record, tracepoints

DEFAULT_ACCEL_ROOT = "/dev/accel"


def _accel_root(euid=None):
    """Root ignores the test seam; non-root may inject a fake tree."""
    return paths.seam_path("XDNA_TRACE_ACCEL_ROOT", DEFAULT_ACCEL_ROOT, euid)


_ACCEL_ROOT_FROM_ENV = paths.import_seam_value("XDNA_TRACE_ACCEL_ROOT")
ACCEL_ROOT = _accel_root()


def _refresh_for_root(euid=None):
    """Revoke import-time env-seam paths before any privileged doctor run."""
    global ACCEL_ROOT
    ACCEL_ROOT = paths.force_root_default(
        ACCEL_ROOT, _ACCEL_ROOT_FROM_ENV, DEFAULT_ACCEL_ROOT, euid,
        env_name="XDNA_TRACE_ACCEL_ROOT",
    )
    tracepoints._refresh_for_root(euid)
    record._refresh_for_root(euid)


MIN_KERNEL = (6, 14)
MIN_TRACE_CMD = (3, 4)

SUDO_HINT = "re-run with sudo to confirm"

# --- uapi (probe-only copy; see module docstring) ---------------------------

DRM_IOCTL_BASE = ord("d")
DRM_COMMAND_BASE = 0x40
# enum amdxdna_drm_ioctl_id (amdxdna_accel.h, 7.3.7 headers):
# CREATE_HWCTX=0 .. EXEC_CMD=6, GET_INFO=7
DRM_AMDXDNA_GET_INFO = 7
# enum amdxdna_drm_get_param (amdxdna_accel.h):
QUERY_CLOCK_METADATA = 3
QUERY_SENSORS = 4
SENSOR_TYPE_POWER = 0
SENSOR_TYPE_COLUMN_UTILIZATION = 1


def _iowr(nr, size):
    # _IOWR(dir=3, 'd', nr, size) per asm-generic/ioctl.h
    return (3 << 30) | (size << 16) | (DRM_IOCTL_BASE << 8) | nr


class _GetInfo(ctypes.Structure):
    _fields_ = [
        ("param", ctypes.c_uint32),
        ("buffer_size", ctypes.c_uint32),
        ("buffer", ctypes.c_uint64),
    ]


class _Sensor(ctypes.Structure):
    _fields_ = [
        ("label", ctypes.c_ubyte * 64),
        ("input", ctypes.c_uint32),
        ("max", ctypes.c_uint32),
        ("average", ctypes.c_uint32),
        ("highest", ctypes.c_uint32),
        ("status", ctypes.c_ubyte * 64),
        ("units", ctypes.c_ubyte * 16),
        ("unitm", ctypes.c_byte),
        ("type", ctypes.c_ubyte),
        ("pad", ctypes.c_ubyte * 6),
    ]


class _Clock(ctypes.Structure):
    _fields_ = [
        ("name", ctypes.c_ubyte * 16),
        ("freq_mhz", ctypes.c_uint32),
        ("pad", ctypes.c_uint32),
    ]


class _ClockMetadata(ctypes.Structure):
    _fields_ = [("mp_npu_clock", _Clock), ("h_clock", _Clock)]


GET_INFO_IOCTL = _iowr(DRM_COMMAND_BASE + DRM_AMDXDNA_GET_INFO, ctypes.sizeof(_GetInfo))

# --- helpers -----------------------------------------------------------------


def _kernel_release_tuple():
    m = re.match(r"(\d+)\.(\d+)", os.uname().release)
    return (int(m.group(1)), int(m.group(2))) if m else None


def _trace_cmd_version(path):
    """Parse `trace-cmd --version` -> (major, minor) or None."""
    try:
        out = subprocess.run(
            [path, "--version"], capture_output=True, text=True, timeout=5
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"(\d+)\.(\d+)", out.stdout + out.stderr)
    return (int(m.group(1)), int(m.group(2))) if m else None


def _find_accel_dev():
    devs = sorted(glob.glob(os.path.join(ACCEL_ROOT, "accel[0-9]*")))
    return devs[0] if devs else None


def _sensor_probe(dev):
    """One GET_INFO probe. Returns (detail, None) or (None, errno-str).

    PROBE ONLY — see module docstring.
    """
    fd = os.open(dev, os.O_RDWR)

    def _query(param, buf):
        gi = _GetInfo(param=param, buffer_size=ctypes.sizeof(buf),
                      buffer=ctypes.addressof(buf))
        # pass the struct itself (its memory buffer), not byref —
        # fcntl.ioctl accepts bytes-like objects and ctypes instances
        fcntl.ioctl(fd, GET_INFO_IOCTL, gi)
        in_size = ctypes.sizeof(buf)
        out_size = gi.buffer_size
        # aie2 fills while capacity remains and DECREMENTS buffer_size,
        # so bytes written = in - out (guard against odd kernels).
        written = in_size - out_size if 0 <= out_size <= in_size else 0
        return bytes(buf)[:written]

    sensors = {}
    try:
        raw = _query(QUERY_SENSORS, (_Sensor * 10)())
        for i in range(len(raw) // ctypes.sizeof(_Sensor)):
            s = _Sensor.from_buffer_copy(raw, i * ctypes.sizeof(_Sensor))
            label = bytes(s.label).split(b"\0")[0].decode(errors="replace")
            units = bytes(s.units).split(b"\0")[0].decode(errors="replace")
            sensors[label] = {
                "type": s.type, "input": s.input, "units": units,
            }
        # NB: unlike the sensors path, aie2_get_clock_metadata leaves
        # buffer_size unchanged — the ioctl returning 0 means the
        # struct (or its prefix) is valid in the buffer as-is.
        fcntl.ioctl(fd, GET_INFO_IOCTL, _GetInfo(
            param=QUERY_CLOCK_METADATA,
            buffer_size=ctypes.sizeof(_ClockMetadata),
            buffer=ctypes.addressof(buf2 := ctypes.create_string_buffer(
                ctypes.sizeof(_ClockMetadata))),
        ))
        clocks = _ClockMetadata.from_buffer_copy(bytes(buf2))
        clock_names = [
            bytes(clocks.mp_npu_clock.name).split(b"\0")[0].decode(errors="replace")
            + f" {clocks.mp_npu_clock.freq_mhz} MHz",
            bytes(clocks.h_clock.name).split(b"\0")[0].decode(errors="replace")
            + f" {clocks.h_clock.freq_mhz} MHz",
        ]
    finally:
        os.close(fd)
    return sensors, clock_names


# --- checks ------------------------------------------------------------------
# Each check returns {id, status, detail, fix}; fix is "" when ok.


def _check_kernel():
    rel = _kernel_release_tuple()
    if rel is None:
        return dict(id="kernel", status="fail",
                    detail=f"cannot parse kernel release {os.uname().release!r}",
                    fix="unexpected release format; report this output")
    if rel < MIN_KERNEL:
        return dict(id="kernel", status="fail",
                    detail=f"kernel {os.uname().release} < required {MIN_KERNEL[0]}.{MIN_KERNEL[1]}",
                    fix="amdxdna is in-tree from 6.14; upgrade the kernel")
    return dict(id="kernel", status="ok",
                detail=f"kernel {os.uname().release}", fix="")


def _check_tracefs():
    root = tracepoints.SYSFS_ROOT
    if not os.path.isdir(root):
        return dict(id="tracefs", status="fail",
                    detail=f"tracefs not mounted at {root}",
                    fix=f"mount -t tracefs none {root}")
    return dict(id="tracefs", status="ok", detail=f"tracefs mounted at {root}", fix="")


def _check_tracefs_readable():
    root = tracepoints.SYSFS_ROOT
    if os.geteuid() != 0:
        return dict(id="tracefs-readable", status="warn",
                    detail=f"tracefs is typically root-only; cannot verify as user",
                    fix=f"sudo: {SUDO_HINT}")
    try:
        os.listdir(os.path.join(root, "events"))
    except OSError as exc:
        return dict(id="tracefs-readable", status="fail",
                    detail=f"cannot read {root}/events: {exc}",
                    fix="re-run with sudo")
    return dict(id="tracefs-readable", status="ok",
                detail=f"{root}/events readable", fix="")


def _check_tracepoints():
    try:
        _, unknown = tracepoints.probe(tracepoints.SYSFS_ROOT)
    except tracepoints.TracepointDrift as exc:
        # probe() wraps the unprivileged-permission case into a drift
        # error (tracepoints.py: PermissionError -> TracepointDrift);
        # that is a needs-sudo, not a kernel mismatch — never FAIL a
        # healthy machine's unprivileged doctor run (privilege
        # model, review-signed).
        if "permission denied" in str(exc).lower():
            return dict(id="tracepoints", status="warn",
                        detail="tracepoint set unreadable without root",
                        fix=f"sudo: {SUDO_HINT}")
        return dict(id="tracepoints", status="fail", detail=str(exc),
                    fix="kernel tracepoint set differs from this parser; update xdna-trace")
    detail = "amdxdna tracepoint set matches parser"
    if unknown:
        detail += f"; unknown (kernel newer than parser, captured but not parsed): {', '.join(unknown)}"
        return dict(id="tracepoints", status="warn", detail=detail,
                    fix="update xdna-trace when a release supporting the new events ships")
    return dict(id="tracepoints", status="ok", detail=detail, fix="")


def _check_accel():
    dev = _find_accel_dev()
    if dev is None:
        return dict(id="accel", status="fail",
                    detail=f"no /dev/accel/* device under {ACCEL_ROOT}",
                    fix="amdxdna driver loaded but no device — check dmesg for accel/ errors")
    return dict(id="accel", status="ok", detail=f"accel device {dev}", fix="")


def _check_trace_cmd():
    # Same trust rule as record/recover: fixed root-owned system paths,
    # never the caller's PATH. Never execute an untrusted binary as root.
    path, err = record._find_trace_cmd()
    if path is None:
        return dict(id="trace-cmd", status="fail",
                    detail=err or "trace-cmd not found",
                    fix="install trace-cmd >= 3.4 in /usr/bin")
    ver = _trace_cmd_version(path)
    if ver is None:
        return dict(id="trace-cmd", status="fail",
                    detail=f"cannot parse {path} --version output",
                    fix="install trace-cmd >= 3.4 (unexpected version output)")
    if ver < MIN_TRACE_CMD:
        return dict(id="trace-cmd", status="fail",
                    detail=f"trace-cmd {ver[0]}.{ver[1]} < required {MIN_TRACE_CMD[0]}.{MIN_TRACE_CMD[1]}",
                    fix="install trace-cmd >= 3.4")
    return dict(id="trace-cmd", status="ok",
                detail=f"trace-cmd {ver[0]}.{ver[1]} at {path}", fix="")


def _check_lock():
    if os.geteuid() != 0:
        return dict(id="lock", status="warn",
                    detail=f"cannot verify capture lock {record.LOCK_PATH} as user",
                    fix=f"sudo: {SUDO_HINT}")
    # honesty note (non-goal "read-only diagnostic"): this check
    # may create the lock file when absent — a deliberate, benign
    # write, identical to what record does on every capture.
    lock_fh, lock_err = record._acquire_capture_lock(record.LOCK_PATH)
    if lock_err is not None:
        return dict(id="lock", status="fail",
                    detail=f"cannot open capture lock {record.LOCK_PATH}: {lock_err}",
                    fix="check /run permissions")
    if lock_fh is None:
        return dict(id="lock", status="fail",
                    detail=f"a capture appears to be in progress (lock: {record.LOCK_PATH})",
                    fix="wait for it, or inspect with recover --help")
    try:
        fcntl.flock(lock_fh, fcntl.LOCK_UN)
    except OSError:
        pass
    finally:
        lock_fh.close()
    return dict(id="lock", status="ok",
                detail=f"capture lock {record.LOCK_PATH} writable and free", fix="")


def _check_sensors():
    dev = _find_accel_dev()
    if dev is None:
        return dict(id="sensors", status="unavailable",
                    detail="skipped: no accel device", fix="")
    if os.geteuid() != 0:
        try:
            os.close(os.open(dev, os.O_RDWR))
        except PermissionError:
            return dict(id="sensors", status="warn",
                        detail="sensor path requires root fd",
                        fix=f"sudo: {SUDO_HINT}")
        except OSError as exc:
            return dict(id="sensors", status="warn",
                        detail=f"cannot open {dev}: {exc}", fix="")
        return dict(id="sensors", status="warn",
                    detail=f"{dev} opened; sensor query not attempted as user",
                    fix=f"sudo: {SUDO_HINT}")
    try:
        sensors, clocks = _sensor_probe(dev)
    except OSError as exc:
        return dict(id="sensors", status="warn",
                    detail=f"sensor ioctl failed on {dev} "
                    f"(kernel {os.uname().release}): {exc} — "
                    "power/clock overlay not possible; capture unaffected",
                    fix="see RESULTS.md for sensor validation status")
    power = next((s for s in sensors.values()
                  if s["type"] == SENSOR_TYPE_POWER), None)
    cols = [s for s in sensors.values()
            if s["type"] == SENSOR_TYPE_COLUMN_UTILIZATION]
    detail = []
    if power:
        detail.append(f"power: {power['input']} {power['units']}")
    else:
        detail.append("power sensor: absent")
    if cols:
        detail.append(f"column utilization: {len(cols)} column(s)")
    detail.append("; ".join(clocks) if clocks else "clock metadata: absent")
    return dict(id="sensors", status="ok", detail=" | ".join(detail), fix="")


def _check_lemonade():
    """Warn-level, last in order: the only check not about this tool's
    prerequisites. 2s timeout, no retries — a diagnostic that hangs is
    worse than a diagnostic with one fewer check."""
    import socket

    host, port = "127.0.0.1", 13305
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(2.0)
    try:
        sock.connect((host, port))
    except OSError:
        return dict(id="lemonade", status="warn",
                    detail=f"Lemonade not reachable at {host}:{port} "
                    "— correlate will have no request journal",
                    fix="start lemonade-server if request correlation is wanted")
    finally:
        sock.close()
    return dict(id="lemonade", status="ok",
                detail=f"Lemonade reachable at {host}:{port}", fix="")


CHECKS = (
    _check_kernel,
    _check_tracefs,
    _check_tracefs_readable,
    _check_tracepoints,
    _check_accel,
    _check_trace_cmd,
    _check_lock,
    _check_sensors,
    _check_lemonade,
)


def _unavailable(result, cause):
    result = dict(result)
    result["status"] = "unavailable"
    result["detail"] = f"skipped ({cause}): {result['detail']}"
    result["fix"] = ""
    return result


def run():
    """Run all checks. Returns ({verdict, checks}, rc)."""
    _refresh_for_root()
    results = [fn() for fn in CHECKS]
    
    by_id = {r["id"]: r for r in results}
    if by_id["tracefs"]["status"] == "fail":
        by_id["tracepoints"].update(_unavailable(by_id["tracepoints"], "no tracefs"))
    failed = any(r["status"] == "fail" for r in results)
    sudo_pending = any(
        r["status"] == "warn" and SUDO_HINT in (r["fix"] or "")
        for r in results
    )
    if failed:
        verdict = "blocked"
        rc = 2
    elif sudo_pending:
        verdict = "partial"
        rc = 0
    else:
        verdict = "ok"
        rc = 0
    return {"verdict": verdict, "checks": results}, rc


def _fmt(report):
    lines = []
    for c in report["checks"]:
        mark = {"ok": "[ok  ]", "warn": "[warn]", "fail": "[FAIL]",
                "unavailable": "[n/a ]"}[c["status"]]
        line = f"{mark} {c['id']}: {c['detail']}"
        if c["fix"]:
            line += f"\n       fix: {c['fix']}"
        lines.append(line)
    lines.append(f"verdict: {report['verdict']}")
    if report["verdict"] == "partial":
        lines.append("run 'sudo xdna-trace doctor' for the full picture")
    return "\n".join(lines)


def main(args):
    report, rc = run()
    if getattr(args, "json", False):
        import json

        print(json.dumps(report, indent=2, allow_nan=False))
    else:
        print(_fmt(report))
    return rc
