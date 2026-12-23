"""Offline fixture tests for `xdna-trace doctor` .

No root, no /sys, no /dev/accel, no trace-cmd, no network: every
check runs against injected roots via monkeypatched module attributes
(the same pattern record tests use; the env vars are read at import,
the attributes at call time).
"""
import json
import os
import stat

import pytest

from xdna_trace import doctor, record
from xdna_trace.cli import build_parser
from xdna_trace.tracepoints import EXPECTED_FMTS, KNOWN_EVENTS, SUBSYSTEM


@pytest.fixture
def healthy(tmp_path, monkeypatch):
    """Everything doctor needs, fake: sysfs, accel, trace-cmd, lock."""
    sysfs = tmp_path / "sys"
    evdir = sysfs / "events" / SUBSYSTEM
    evdir.mkdir(parents=True)
    (evdir / "enable").write_text("0\n")
    for name in KNOWN_EVENTS:
        d = evdir / name
        d.mkdir()
        (d / "enable").write_text("0\n")
        fmt = "format:fake\n"
        if name == "xdna_job":
            # the parser requires field:hwctx (tracepoints.REQUIRED_FIELDS)
            fmt += "field:hwctx u32;\n"
        (d / "format").write_text(
            fmt + 'print fmt: "%s"\n' % EXPECTED_FMTS[name][0])

    accel = tmp_path / "dev" / "accel"
    accel.mkdir(parents=True)
    (accel / "accel0").write_text("")

    bindir = tmp_path / "bin"
    bindir.mkdir()
    stub = bindir / "trace-cmd"
    stub.write_text("#!/bin/sh\necho 'trace-cmd version 3.4.0'\n")
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)

    monkeypatch.setattr(tracepoints_mod, "SYSFS_ROOT", str(sysfs))
    monkeypatch.setattr(doctor, "ACCEL_ROOT", str(accel))
    monkeypatch.setattr(record, "LOCK_PATH", str(tmp_path / "lock"))
    monkeypatch.setattr(record.os, "geteuid", lambda: 0)
    monkeypatch.setattr(doctor, "_kernel_release_tuple", lambda: (6, 14))
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ["PATH"])
    # Inject the test-owned trace-cmd stub through the fixed path list,
    # accepting only this path past root-ownership validation.
    real_validate = record._validate_trace_cmd

    def validate(path):
        if path == str(stub):
            return None
        return real_validate(path)

    monkeypatch.setattr(record, "_validate_trace_cmd", validate)
    monkeypatch.setattr(record, "TRACE_CMD_PATHS", (str(stub),))
    monkeypatch.setattr(record, "TRACE_CMD", record._TRACE_CMD_NAME)
    # sensors: accel0 is a regular file -> ioctl fails -> warn path
    return type("Env", (), {"sysfs": sysfs, "tmp": tmp_path})()


from xdna_trace import tracepoints as tracepoints_mod  # noqa: E402


def _run(capsys, json=False):
    args = build_parser().parse_args(["doctor"] + (["--json"] if json else []))
    rc = doctor.main(args)
    out = capsys.readouterr()
    return rc, out.out, out.err


def _json_report(out):
    return json.loads(out)


# --- verdicts and rc ---------------------------------------------------------


def test_healthy_machine_ok_or_partial(healthy, capsys):
    """Healthy fixtures as root: no fails. sensors warns (ioctl on a
    regular file), lemonade warns (not running) -> verdict ok (no
    sudo-pending warns as root), rc 0."""
    rc, out, _ = _run(capsys)
    assert rc == 0
    assert "verdict: ok" in out
    assert "[FAIL]" not in out


def test_json_mirrors_text(healthy, capsys):
    rc, out, _ = _run(capsys, json=True)
    assert rc == 0
    report = _json_report(out)
    ids = [c["id"] for c in report["checks"]]
    assert ids == ["kernel", "tracefs", "tracefs-readable", "tracepoints",
                   "accel", "trace-cmd", "lock", "sensors", "lemonade"]
    assert report["verdict"] in ("ok", "partial")
    for c in report["checks"]:
        assert c["status"] in ("ok", "warn", "fail", "unavailable")


def test_unprivileged_partial_verdict(healthy, monkeypatch, capsys):
    """The privilege-model contract: unprivileged -> privileged checks
    WARN with the sudo hint, verdict partial, rc 0 — never fail."""
    monkeypatch.setattr(record.os, "geteuid", lambda: 1000)
    rc, out, _ = _run(capsys)
    assert rc == 0
    assert "verdict: partial" in out
    assert "sudo" in out
    assert "[FAIL]" not in out


def test_json_partial_distinct_from_ok(healthy, monkeypatch, capsys):
    monkeypatch.setattr(record.os, "geteuid", lambda: 1000)
    rc, out, _ = _run(capsys, json=True)
    assert rc == 0
    assert _json_report(out)["verdict"] == "partial"


# --- blocking failures -------------------------------------------------------


def test_kernel_too_old_blocked(healthy, monkeypatch, capsys):
    monkeypatch.setattr(doctor, "_kernel_release_tuple", lambda: (6, 5))
    rc, out, _ = _run(capsys)
    assert rc == 2
    assert "verdict: blocked" in out
    assert "[FAIL] kernel" in out


def test_tracefs_absent_distinct_message(healthy, monkeypatch, capsys):
    """F-03: no tracefs mount at all gets the MOUNT hint, not the
    driver hint. tracepoints is unavailable (cause), not fail."""
    monkeypatch.setattr(tracepoints_mod, "SYSFS_ROOT",
                        str(healthy.tmp / "no-such"))
    rc, out, _ = _run(capsys, json=True)
    assert rc == 2
    report = _json_report(out)
    by_id = {c["id"]: c for c in report["checks"]}
    assert by_id["tracefs"]["status"] == "fail"
    assert "mount -t tracefs" in by_id["tracefs"]["fix"]
    assert by_id["tracepoints"]["status"] == "unavailable"
    assert "no tracefs" in by_id["tracepoints"]["detail"]


def test_tracepoints_drift_fail(healthy, monkeypatch, capsys):
    """Parser-required events missing -> fail (drift), not crash."""
    import shutil

    shutil.rmtree(healthy.sysfs / "events" / SUBSYSTEM / "xdna_job")
    rc, out, _ = _run(capsys)
    assert rc == 2
    assert "[FAIL] tracepoints" in out


def test_unknown_tracepoints_warn_not_fail(healthy, capsys):
    """W4 closure: kernel-newer-than-parser path is fixture-testable."""
    extra = healthy.sysfs / "events" / SUBSYSTEM / "xdna_new_event"
    extra.mkdir()
    (extra / "enable").write_text("0\n")
    (extra / "format").write_text("format:fake\n")
    rc, out, _ = _run(capsys, json=True)
    assert rc == 0
    report = _json_report(out)
    tp = next(c for c in report["checks"] if c["id"] == "tracepoints")
    assert tp["status"] == "warn"
    assert "xdna_new_event" in tp["detail"]


def test_trace_cmd_missing_blocked(healthy, monkeypatch, capsys):
    monkeypatch.setattr(record, "TRACE_CMD_PATHS", ())
    monkeypatch.setattr(record, "TRACE_CMD", record._TRACE_CMD_NAME)
    rc, out, _ = _run(capsys)
    assert rc == 2
    assert "trace-cmd" in out
    assert "Traceback" not in out


def test_lock_held_blocked(healthy, capsys):
    import fcntl

    fh = open(healthy.tmp / "lock", "w")
    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        rc, out, _ = _run(capsys)
        assert rc == 2
        assert "[FAIL] lock" in out
    finally:
        fh.close()


def test_accel_absent_blocked(healthy, monkeypatch, capsys):
    monkeypatch.setattr(doctor, "ACCEL_ROOT",
                        str(healthy.tmp / "no-accel"))
    rc, out, _ = _run(capsys)
    assert rc == 2
    assert "check dmesg" in out


# --- unit edges --------------------------------------------------------------


def test_kernel_release_suffixes():
    monkey = pytest.MonkeyPatch()
    for rel, want in [
        ("6.14.0-arch1-1", (6, 14)),
        ("6.14-rc6", (6, 14)),
        ("7.3.7-arch1-1", (7, 3)),
        ("6.9.1", (6, 9)),
    ]:
        monkey.setattr(doctor.os, "uname",
                       lambda r=rel: type("U", (), {"release": r})())
        assert doctor._kernel_release_tuple() == want, rel
    monkey.setattr(doctor.os, "uname",
                   lambda: type("U", (), {"release": "weird"})())
    assert doctor._kernel_release_tuple() is None
    monkey.undo()


def test_trace_cmd_version_parse(tmp_path):
    def stub_with(text):
        stub = tmp_path / "tc"
        stub.write_text(f"#!/bin/sh\ncat <<'E'\n{text}\nE\n")
        stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
        return str(stub)

    assert doctor._trace_cmd_version(stub_with("trace-cmd version 3.4.0")) == (3, 4)
    assert doctor._trace_cmd_version(stub_with("3.2")) == (3, 2)
    assert doctor._trace_cmd_version(stub_with("garbage, no version")) is None
    assert doctor._trace_cmd_version(str(tmp_path / "missing")) is None


def test_sensor_probe_reported_as_warn_on_regular_file(healthy, capsys):
    """accel0 is a regular file in fixtures: the probe must degrade to
    warn (capture unaffected), never crash or fail."""
    rc, out, _ = _run(capsys, json=True)
    report = _json_report(out)
    sensors = next(c for c in report["checks"] if c["id"] == "sensors")
    assert sensors["status"] in ("warn", "ok")
    assert "capture unaffected" in sensors["detail"] or "capture" not in sensors["fix"]


def test_unprivileged_tracepoints_warn_never_fail(healthy, monkeypatch, capsys):
    """Live-found bug: probe() wraps PermissionError into TracepointDrift
    with 'permission denied' text — doctor must demote that to the
    needs-sudo warn, not FAIL the unprivileged verdict."""
    monkeypatch.setattr(record.os, "geteuid", lambda: 1000)
    # real tracefs on the test runner is unreadable as user -> probe
    # raises the permission-wrapped drift; if a runner has readable
    # tracefs, force the wrapped message via a nonexistent-but-locked
    # path is not possible — so simulate by pointing probe at a dir
    # with mode 000.
    import stat as _stat
    locked = healthy.tmp / "locked-tracefs"
    locked.mkdir()
    os.chmod(locked, 0)
    monkeypatch.setattr(tracepoints_mod, "SYSFS_ROOT", str(locked))
    try:
        rc, out, _ = _run(capsys, json=True)
    finally:
        os.chmod(locked, _stat.S_IRWXU)
    report = _json_report(out)
    tp = next(c for c in report["checks"] if c["id"] == "tracepoints")
    assert tp["status"] == "warn", tp
    assert "sudo" in tp["fix"]
    assert report["verdict"] != "blocked"


def test_accel_env_seam_ignored_for_root_and_honored_nonroot(monkeypatch):
    monkeypatch.setenv("XDNA_TRACE_ACCEL_ROOT", "/fake/accel")
    assert doctor._accel_root(euid=0) == "/dev/accel"
    assert doctor._accel_root(euid=1000) == "/fake/accel"
    monkeypatch.delenv("XDNA_TRACE_ACCEL_ROOT")
    assert doctor._accel_root(euid=1000) == "/dev/accel"
