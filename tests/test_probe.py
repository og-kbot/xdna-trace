import pytest


def test_permission_denied_suggests_sudo(tmp_path, monkeypatch):
    """tracefs mode-0700 (the distro default) must not be misreported
    as 'driver not loaded' — it should say re-run with sudo."""
    from xdna_trace import tracepoints

    locked = tmp_path / "tracing"
    (locked / "events" / tracepoints.SUBSYSTEM).mkdir(parents=True)
    # a test process cannot own a dir it cannot read, so simulate the
    # root-owned-mode-0700 tracefs at the syscall boundary
    monkeypatch.setattr(
        tracepoints.os, "listdir",
        lambda _: (_ for _ in ()).throw(PermissionError(13, "Permission denied")))

    with pytest.raises(tracepoints.TracepointDrift) as excinfo:
        tracepoints.probe(str(locked))
    assert "sudo" in str(excinfo.value)
    assert "driver loaded" not in str(excinfo.value)
