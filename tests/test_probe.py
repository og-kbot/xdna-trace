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


def _make_sysfs(tmp_path, formats, extra_events=()):
    """Build a fake tracefs events/amdxdna tree."""
    from xdna_trace import tracepoints
    root = tmp_path / "tracing"
    base = root / "events" / tracepoints.SUBSYSTEM
    names = list(formats) + list(extra_events)
    for name in names:
        d = base / name
        d.mkdir(parents=True)
        text = formats.get(name, "name: %s\nfield:hwctx u32;\n" % name)
        if "print fmt:" not in text:
            expected = tracepoints.EXPECTED_FMTS.get(name)
            text += 'print fmt: "%s"\n' % (expected[0] if expected else "")
        (d / "format").write_text(text)
    return str(root)


def test_probe_clean_set_passes(tmp_path):
    from xdna_trace import tracepoints
    fmts = {name: "name: %s\nfield:hwctx u32;\n" % name
            for name in tracepoints.KNOWN_EVENTS}
    formats, unknown = tracepoints.probe(_make_sysfs(tmp_path, fmts))
    assert set(formats) == set(tracepoints.KNOWN_EVENTS)
    assert unknown == []


def test_probe_reports_unknown_events(tmp_path):
    from xdna_trace import tracepoints
    fmts = {name: "name: %s\n" % name for name in tracepoints.KNOWN_EVENTS}
    fmts["xdna_job"] += "field:hwctx u32;\n"
    _, unknown = tracepoints.probe(_make_sysfs(tmp_path, fmts, extra_events=("xdna_new_thing",)))
    assert unknown == ["xdna_new_thing"]


def test_field_drift_raises(tmp_path):
    """Same event names, renamed field: the v7.2 amdxdna tracing
    rework case. Event-set checks pass; field check must catch it."""
    from xdna_trace import tracepoints
    fmts = {name: "name: %s\n" % name for name in tracepoints.KNOWN_EVENTS}
    fmts["xdna_job"] = "name: xdna_job\nfield:ctx_id u32;\n"  # hwctx renamed
    with pytest.raises(tracepoints.TracepointDrift) as excinfo:
        tracepoints.probe(_make_sysfs(tmp_path, fmts))
    assert "xdna_job.hwctx" in str(excinfo.value)
    assert "field drift" in str(excinfo.value)


def test_check_fields_unit():
    from xdna_trace import tracepoints
    assert tracepoints.check_fields({"xdna_job": "field:hwctx u32;\n"}) == []
    drift = tracepoints.check_fields({"xdna_job": "field:ctx_id u32;\n"})
    assert drift == ["xdna_job.hwctx"]
    assert tracepoints.check_fields({}) == ["xdna_job.hwctx"]

def test_check_fields_matches_real_data_loc_shape():
    from xdna_trace import tracepoints
    # Real 7.3.8 format: "field:__data_loc char[] name;" — name is
    # the last token before ';'. Synthetic fixtures write the
    # opposite shape; both must be accepted.
    real = "field:__data_loc char[] name;\nfield:u64 seq;\n"
    assert tracepoints.check_fields({"xdna_job": real}) == []
    old_real = "field:__data_loc char[] hwctx;\n"
    assert tracepoints.check_fields({"xdna_job": old_real}) == []
    neither = "field:__data_loc char[] other;\n"
    assert tracepoints.check_fields({"xdna_job": neither}) == ["xdna_job.hwctx"]


def test_print_fmt_drift_raises(tmp_path):
    """B-01: the parser keys on the print-fmt STRING; a changed string
    must raise drift even when all field names are intact."""
    import pytest
    from xdna_trace import tracepoints
    fmts = {}
    for name in tracepoints.KNOWN_EVENTS:
        fields = "field:__data_loc char[] name;\n" if name == "xdna_job" else ""
        fmt = ("name: %s\n%s" % (name, fields)
               + 'print fmt: "%s"\n' % tracepoints.EXPECTED_FMTS[name][0])
        fmts[name] = fmt
    # break xdna_job's fmt in a way fields cannot see
    fmts["xdna_job"] = fmts["xdna_job"].replace("fence=(context:%llu", "fence=(ctx:%llu")
    root = _make_sysfs(tmp_path, fmts)
    with pytest.raises(tracepoints.TracepointDrift) as excinfo:
        tracepoints.probe(root)
    assert "print-fmt drift" in str(excinfo.value)
    assert "xdna_job.print_fmt" in str(excinfo.value)


def test_legacy_and_current_mbox_print_fmts_accepted(tmp_path):
    """Kernel 7.3.9 dropped msg_id/opcode from mbox_irq_handle and
    mbox_rx_worker print fmts; both the legacy and current strings are
    known-good, anything else is still drift."""
    from xdna_trace import tracepoints

    def build(mbox_fmt):
        fmts = {name: "name: %s\n" % name
                for name in tracepoints.KNOWN_EVENTS}
        fmts["xdna_job"] += "field:hwctx u32;\n"
        for name in tracepoints.KNOWN_EVENTS:
            if name in ("mbox_irq_handle", "mbox_rx_worker"):
                fmt = mbox_fmt
            else:
                fmt = tracepoints.EXPECTED_FMTS[name][0]
            fmts[name] += 'print fmt: "%s"\n' % fmt
        return fmts

    for mbox_fmt in ("%s.%d", "%s.%d id 0x%x opcode 0x%x"):
        root = _make_sysfs(tmp_path / ("ok" + str(len(mbox_fmt))),
                           build(mbox_fmt))
        formats, unknown = tracepoints.probe(root)
        assert unknown == []
        assert "mbox_irq_handle" in formats

    root = _make_sysfs(tmp_path / "bad", build("%s:%d"))
    with pytest.raises(tracepoints.TracepointDrift) as excinfo:
        tracepoints.probe(root)
    assert "mbox_irq_handle.print_fmt" in str(excinfo.value)
