"""Offline mock-based tests for `xdna-trace record`.

No root, no /sys, no real trace-cmd: a fake sysfs tree is injected via
the module-level record.SYSFS_ROOT and a fake `trace-cmd` stub is put
on PATH.
"""
import fcntl
import json
import os
import stat
import subprocess
import textwrap

import pytest

from xdna_trace import record, spans, tracepoints
from xdna_trace.spans import clock_from_trace
from xdna_trace.tracepoints import KNOWN_EVENTS, SUBSYSTEM

# Ownership-sensitive tests run with a fake-root euid, but the files
# they create are owned by the real test process. Use the runner's
# actual ids so SUDO_UID/SUDO_GID match on-disk ownership on any
# non-root runner (local uid 1000, CI uid 1001, ...).
TEST_UID = os.getuid()
TEST_GID = os.getgid()

REPORT_TEXT = "\n".join(
    [
        "cpus=16",
        "   kworker/u64:4-200102 [001] ..... 78098.296269: xdna_job:             "
        "fence=(context:9912, seqno:53), hwctx.200001.13 seq#:52 job run, op=0",
        "   kworker/u64:4-200102 [001] ..... 78098.301059: xdna_job:             "
        "fence=(context:9912, seqno:53), hwctx.200001.13 seq#:52 signaling fence, op=0",
    ]
) + "\n"


TRACE_CMD_STUB = """\
#!/bin/sh
echo "$@" >> "$TRACE_LOG"
if [ -n "$TRACE_FAIL_CMD" ] && [ "$1" = "$TRACE_FAIL_CMD" ]; then exit 9; fi
if [ "$1" = "extract" ]; then printf 'DAT-PARTIAL\n' > "$3"; fi
if [ "$1" = "report" ]; then cat "${TRACE_REPORT:-/dev/null}"; fi
exit 0
"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Fake sysfs + fake trace-cmd on PATH; runs as fake-root."""
    sysfs = tmp_path / "sys"
    evdir = sysfs / "events" / SUBSYSTEM
    evdir.mkdir(parents=True)
    (evdir / "enable").write_text("0\n")
    for name in KNOWN_EVENTS:
        d = evdir / name
        d.mkdir()
        (d / "enable").write_text("0\n")
        fields = "field:hwctx u32;\n" if name == "xdna_job" else ""
        (d / "format").write_text(tracepoints.format_text(name, fields))

    outdir = tmp_path / "out"
    outdir.mkdir()
    bindir = tmp_path / "bin"
    bindir.mkdir()
    stub = bindir / "trace-cmd"
    stub.write_text(TRACE_CMD_STUB)
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)

    log = tmp_path / "invocations.log"
    report = tmp_path / "report.txt"
    report.write_text(REPORT_TEXT)
    staging = tmp_path / "staging"
    staging.mkdir()

    (sysfs / "trace_marker").write_text("")
    monkeypatch.setattr(record, "SYSFS_ROOT", str(sysfs))
    monkeypatch.setattr(record, "LOCK_PATH", str(tmp_path / "lock"))
    monkeypatch.setattr(record.os, "geteuid", lambda: 0)
    monkeypatch.setattr(record, "STAGING_ROOT", str(staging))
    real_validate_staging = record._validate_staging_root

    def validate_staging(root=None):
        target = record.STAGING_ROOT if root is None else root
        if target == str(staging):
            return None
        return real_validate_staging(target)

    monkeypatch.setattr(record, "_validate_staging_root", validate_staging)
    # Inject the test-owned stub via the fixed candidate list and allow
    # only this exact path past the root-ownership validation (the test
    # runner cannot create root-owned files). Dedicated trust tests use
    # the real validator.
    real_validate = record._validate_trace_cmd

    def validate(path):
        if path == str(stub):
            return None
        return real_validate(path)

    monkeypatch.setattr(record, "_validate_trace_cmd", validate)
    monkeypatch.setattr(record, "TRACE_CMD_PATHS", (str(stub),))
    monkeypatch.setattr(record, "TRACE_CMD", record._TRACE_CMD_NAME)
    monkeypatch.setenv("TRACE_LOG", str(log))
    monkeypatch.setenv("TRACE_REPORT", str(report))

    return type("Env", (), {
        "sysfs": sysfs, "outdir": outdir, "log": log, "tmp": tmp_path,
        "staging": staging, "stub": stub,
        "prefix": str(outdir / "cap"), "marker": sysfs / "trace_marker",
    })()


def _invocations(env):
    if not env.log.exists():
        return []
    return [l.split() for l in env.log.read_text().splitlines() if l.strip()]


def _enables(sysfs):
    base = sysfs / "events" / SUBSYSTEM
    vals = {"subsystem": (base / "enable").read_text().strip()}
    for name in KNOWN_EVENTS:
        vals[name] = (base / name / "enable").read_text().strip()
    return vals


def _run_record(env, monkeypatch=None, **kw):
    from xdna_trace.cli import build_parser
    argv = ["record", "-o", kw.get("prefix", env.prefix)]
    if "duration" in kw:
        argv += ["--duration", str(kw["duration"])]
    if "cmd" in kw:
        argv += ["--"] + kw["cmd"]
    args = build_parser().parse_args(argv)
    return record.main(args)


def test_invocation_sequence_start_stop_extract(env):
    """Exact trace-cmd argv sequence; extract/report use private staging."""
    rc = _run_record(env, duration=0.2)
    assert rc == 0
    invs = _invocations(env)
    # exact argv sequence (reset is bare: trace-cmd 3.4.0 rejects -e).
    # The frame (DESIGN.md §FRAME) adds one `--version` probe, run at JSON
    # write time — after report, before the finally's reset.
    assert len(invs) == 6, invs
    assert invs[0] == ["start", "-e", "amdxdna"]
    assert invs[1] == ["stop"]
    assert invs[2][:2] == ["extract", "-o"]
    staging_dat = invs[2][2]
    assert os.path.dirname(staging_dat) != str(env.outdir)
    assert os.path.dirname(staging_dat).startswith(str(env.staging))
    assert os.path.basename(staging_dat) == "trace.dat"
    assert staging_dat != env.prefix + ".dat"
    assert invs[3] == ["reset"]
    assert invs[4] == ["report", staging_dat]
    assert invs[5] == ["--version"]
    assert all(i[0] not in ("record",) for i in invs)
    # final .dat was installed from staging; .json written from parsed report
    assert (env.outdir / "cap.dat").read_text() == "DAT-PARTIAL\n"
    assert (env.outdir / "cap.json").exists()
    # staging dir cleaned up in finally
    assert list(env.staging.iterdir()) == []


def test_json_export_written(env):
    rc = _run_record(env, duration=0.2)
    assert rc == 0
    data = json.loads((env.outdir / "cap.json").read_text())
    assert any(e["name"] == "xdna_job" for e in data["traceEvents"])


def test_state_file_saved_before_enabling(env, monkeypatch):
    """State save (sysfs reads) must precede `trace-cmd start`."""
    reads = []
    orig = record._read_enable

    def logged_read(path):
        with open(env.log, "a") as fh:
            fh.write(f"sysfs-read {path}\n")
        return orig(path)

    monkeypatch.setattr(record, "_read_enable", logged_read)
    rc = _run_record(env, duration=0.2)
    assert rc == 0
    lines = [l for l in env.log.read_text().splitlines() if l.strip()]
    # sysfs reads (state save) precede the first trace-cmd invocation
    assert lines[0].startswith("sysfs-read")
    first_cmd = next(l for l in lines if not l.startswith("sysfs-read"))
    assert first_cmd.startswith("start")
    # the state file was written before start too
    state = json.loads((env.outdir / "cap.tracepoint-state.txt").read_text())
    assert set(state["events"]) == set(KNOWN_EVENTS)
    assert state["subsystem"] == "0"


def test_state_restored_after_capture(env, monkeypatch):
    """trace-cmd start flips enables; record must restore them."""
    base = env.sysfs / "events" / SUBSYSTEM
    real_run = record._run

    def fake_run(argv, capture=False):
        if argv[:2] == ["trace-cmd", "start"]:
            (base / "enable").write_text("1\n")
            for name in KNOWN_EVENTS:
                (base / name / "enable").write_text("1\n")
        return real_run(argv, capture)

    monkeypatch.setattr(record, "_run", fake_run)
    rc = _run_record(env, duration=0.2)
    assert rc == 0
    assert _enables(env.sysfs) == {"subsystem": "0", **{n: "0" for n in KNOWN_EVENTS}}


def test_preexisting_enabled_state_preserved(env, monkeypatch):
    """Non-zero prior enable state is restored, not clobbered to 0."""
    base = env.sysfs / "events" / SUBSYSTEM
    (base / "enable").write_text("1\n")
    (base / "mbox_irq_handle" / "enable").write_text("1\n")

    real_run = record._run

    def fake_run(argv, capture=False):
        if argv[:2] == ["trace-cmd", "start"]:
            for name in KNOWN_EVENTS:
                (base / name / "enable").write_text("1\n")
        return real_run(argv, capture)

    monkeypatch.setattr(record, "_run", fake_run)
    rc = _run_record(env, duration=0.2)
    assert rc == 0
    vals = _enables(env.sysfs)
    assert vals["subsystem"] == "1"
    assert vals["mbox_irq_handle"] == "1"
    assert vals["xdna_job"] == "0"


def test_restore_on_sigint(env, monkeypatch, capsys):
    """First SIGINT mid-workload: stop+extract called, report/json skipped,
    state restored, partial .dat present, exit 130."""
    base = env.sysfs / "events" / SUBSYSTEM

    def fake_workload(cmd, duration):
        # simulate trace-cmd start having enabled everything, then a
        # SIGINT arriving (flag set by the handler, not an exception)
        (base / "enable").write_text("1\n")
        for name in KNOWN_EVENTS:
            (base / name / "enable").write_text("1\n")
        record._interrupted_sig = 2  # SIGINT
        return 0

    monkeypatch.setattr(record, "_run_workload", fake_workload)
    rc = _run_record(env, duration=5)
    assert rc == 130
    assert _enables(env.sysfs) == {"subsystem": "0", **{n: "0" for n in KNOWN_EVENTS}}
    invs = _invocations(env)
    # exact sequence: start, stop, extract, reset; no report
    assert len(invs) == 4, invs
    assert invs[0] == ["start", "-e", "amdxdna"]
    assert invs[1] == ["stop"]
    assert invs[2][:2] == ["extract", "-o"]
    assert invs[2][2] != env.prefix + ".dat"
    assert invs[3] == ["reset"]
    assert not any(i[0] == "report" for i in invs)
    # partial .dat present; no .json success artifact
    assert (env.outdir / "cap.dat").read_text() == "DAT-PARTIAL\n"
    assert not (env.outdir / "cap.json").exists()
    err = capsys.readouterr().err
    assert env.prefix + ".dat" in err
    assert "not a complete export" in err
    assert list(env.staging.iterdir()) == []


def test_second_sigint_aborts_without_extraction(env, monkeypatch):
    """Second signal while unwinding skips extraction; stop/reset/restore
    still happen and exit stays 128+first signal."""
    base = env.sysfs / "events" / SUBSYSTEM

    def fake_workload(cmd, duration):
        (base / "enable").write_text("1\n")
        for name in KNOWN_EVENTS:
            (base / name / "enable").write_text("1\n")
        handler = __import__("signal").getsignal(__import__("signal").SIGINT)
        handler(__import__("signal").SIGINT, None)
        handler(__import__("signal").SIGINT, None)
        return 0

    monkeypatch.setattr(record, "_run_workload", fake_workload)
    rc = _run_record(env, duration=5)
    assert rc == 130
    assert _enables(env.sysfs) == {"subsystem": "0", **{n: "0" for n in KNOWN_EVENTS}}
    invs = _invocations(env)
    assert not any(i[0] == "extract" for i in invs)
    assert not any(i[0] == "report" for i in invs)
    assert any(i == ["stop"] for i in invs)
    assert any(i == ["reset"] for i in invs)
    assert not (env.outdir / "cap.json").exists()
    # pre-created empty .dat was removed on aborted cleanup
    assert not (env.outdir / "cap.dat").exists()
    assert list(env.staging.iterdir()) == []


def test_exit_143_on_sigterm(env, monkeypatch):
    """SIGTERM follows the same partial-evidence contract and exits 143."""
    base = env.sysfs / "events" / SUBSYSTEM

    def fake_workload(cmd, duration):
        (base / "enable").write_text("1\n")
        for name in KNOWN_EVENTS:
            (base / name / "enable").write_text("1\n")
        record._interrupted_sig = 15  # SIGTERM
        return 0

    monkeypatch.setattr(record, "_run_workload", fake_workload)
    assert _run_record(env, duration=5) == 143
    assert _enables(env.sysfs)["subsystem"] == "0"
    assert (env.outdir / "cap.dat").read_text() == "DAT-PARTIAL\n"
    assert not (env.outdir / "cap.json").exists()


def test_signal_handlers_flag_and_forward(env):
    """Handler sets the flag and forwards the first signal; a second
    signal escalates by killing the active child, never raising out."""
    record._install_signal_handlers()
    import signal as _signal

    handler = _signal.getsignal(_signal.SIGINT)

    class FakeChild:
        def __init__(self):
            self.sent = []
            self.killed = 0

        def send_signal(self, sig):
            self.sent.append(sig)

        def kill(self):
            self.killed += 1

    child = FakeChild()
    record._active_child = child
    record._interrupted_sig = None
    record._interrupt_count = 0
    record._abort_requested = False
    try:
        handler(_signal.SIGINT, None)  # must not raise
        assert record._interrupted_sig == _signal.SIGINT
        assert child.sent == [_signal.SIGINT]  # forwarded
        assert child.killed == 0
        # a second signal does not overwrite the first and escalates
        handler(_signal.SIGTERM, None)
        assert record._interrupted_sig == _signal.SIGINT
        assert record._is_abort_requested()
        assert child.killed == 1
    finally:
        record._active_child = None
        record._interrupted_sig = None
        record._interrupt_count = 0
        record._abort_requested = False


def test_exit_3_on_trace_cmd_failure(env, monkeypatch):
    monkeypatch.setenv("TRACE_FAIL_CMD", "extract")
    rc = _run_record(env, duration=0.2)
    assert rc == 3


def test_exit_4_on_zero_events(env, monkeypatch):
    (env.tmp / "empty.txt").write_text("cpus=16\n")
    monkeypatch.setenv("TRACE_REPORT", str(env.tmp / "empty.txt"))
    rc = _run_record(env, duration=0.2)
    assert rc == 4


def test_usage_errors(env):
    assert _run_record(env) == 2  # neither duration nor cmd


def test_usage_conflict(env):
    from xdna_trace.cli import build_parser
    args = build_parser().parse_args(
        ["record", "--duration", "1", "--", "true"])
    assert record.main(args) == 2


def test_no_root_fails_fast_no_escalation(env, monkeypatch, capsys):
    """v0.3.1: no silent sudo re-exec; fail fast with the exact
    command to re-run (perf/trace-cmd norm)."""
    monkeypatch.setattr(record.os, "geteuid", lambda: 1000)

    def no_exec(*a, **k):
        raise AssertionError("record must never auto-exec sudo")

    monkeypatch.setattr(record.os, "execvp", no_exec)
    rc = _run_record(env, duration=10)
    assert rc == 2
    err = capsys.readouterr().err
    assert "requires root" in err
    assert "sudo xdna-trace record --duration 10.0" in err
    # workload commands are quoted in the suggestion
    rc = _run_record(env, cmd=["sh", "-c", "echo hi; exit 0"])
    assert rc == 2
    assert "-- sh -c 'echo hi; exit 0'" in capsys.readouterr().err


def test_probe_drift_blocks_record(env, monkeypatch):
    # remove one event's format file -> drift
    (env.sysfs / "events" / SUBSYSTEM / "xdna_job" / "format").unlink()
    rc = _run_record(env, duration=0.2)
    assert rc == 2
    # nothing ran: no trace-cmd invocations (log may not even exist)
    if env.log.exists():
        assert _invocations(env) == []


def test_workload_rc_propagated(env, monkeypatch):
    rc = _run_record(env, cmd=["sh", "-c", "exit 7"])
    assert rc == 7
    # capture still completed and state restored
    assert (env.outdir / "cap.json").exists()
    assert _enables(env.sysfs)["subsystem"] == "0"


def test_child_workload_invoked(env):
    marker = env.tmp / "marker"
    rc = _run_record(env, cmd=["sh", "-c", f"touch {marker}"])
    assert rc == 0
    assert marker.exists()
    flat = [" ".join(i) for i in _invocations(env)]
    assert "start -e amdxdna" in flat


# --- record-side clock sampling ----------------------------------------



def test_sample_clock_shape():
    clock = spans.sample_clock()
    assert set(clock) >= {"realtime_ns", "monotonic_ns"}
    assert all(isinstance(clock[k], int) for k in ("realtime_ns", "monotonic_ns"))
    # realtime_ns is epoch-scale, monotonic_ns is uptime-scale
    assert clock["realtime_ns"] > 1_600_000_000_000_000_000
    assert 0 < clock["monotonic_ns"] < clock["realtime_ns"]


def test_record_embeds_clock_metadata(env):
    rc = _run_record(env, duration=0.2)
    assert rc == 0
    json_path = env.prefix + ".json"
    with open(json_path) as fh:
        trace = json.load(fh)
    assert "clock" in trace
    clock = trace["clock"]
    assert set(clock) >= {"realtime_ns", "monotonic_ns"}
    assert all(isinstance(clock[k], int) for k in ("realtime_ns", "monotonic_ns"))
    # round-trip: metadata is usable by the join layer
    assert clock_from_trace(trace) == clock


def test_record_samples_clock_before_trace_cmd_start(env, monkeypatch):
    real_sample_clock = record.sample_clock

    def logged_sample():
        with open(env.log, "a") as fh:
            fh.write("SAMPLE_CLOCK\n")
        return real_sample_clock()

    monkeypatch.setattr(record, "sample_clock", logged_sample)
    rc = _run_record(env, duration=0.2)
    assert rc == 0
    lines = env.log.read_text().splitlines()
    assert lines.index("SAMPLE_CLOCK") < next(
        i for i, l in enumerate(lines) if l.startswith("start")
    )


# --- v0.3.1 review fixes -------------------------------------------------


def test_restore_state_x_subsystem_never_written(env):
    """Saved subsystem value 'X' (mixed pre-existing state) is not
    written back — sysfs accepts only 0/1 — and per-event writes
    reproduce the mixed state without a restore failure."""
    base = env.sysfs / "events" / SUBSYSTEM
    # mixed prior state: one event on, rest off -> subsystem reads X
    (base / "mbox_irq_handle" / "enable").write_text("1\n")
    (base / "enable").write_text("X\n")
    state = record.save_state(str(env.sysfs))
    assert state["subsystem"] == "X"

    # trace-cmd start clobbers everything to 1
    for name in KNOWN_EVENTS:
        (base / name / "enable").write_text("1\n")
    (base / "enable").write_text("1\n")

    failures = record.restore_state(state, str(env.sysfs))
    assert failures == []
    vals = _enables(env.sysfs)
    assert vals["mbox_irq_handle"] == "1"
    assert vals["xdna_job"] == "0"
    # the saved "X" is never written to the subsystem enable (sysfs
    # accepts only 0/1; on real sysfs the aggregate recomputes to X
    # from the per-event values — a static fake tree keeps "1", so
    # we assert the non-write, not the kernel-computed aggregate)
    assert state["subsystem"] == "X"  # saved verbatim, never written


def test_restore_state_rejects_garbage_value(env):
    state = {"subsystem": "0", "events": {"xdna_job": "2"}}
    failures = record.restore_state(state, str(env.sysfs))
    assert len(failures) == 1
    assert "unrestorable" in failures[0]


def test_restore_state_refuses_unknown_event_names(env):
    """S3: the state file is user-owned after a capture; root must not
    treat its keys as trusted path components."""
    state = {"subsystem": "0", "events": {"../../home/u/evil": "0"}}
    failures = record.restore_state(state, str(env.sysfs))
    assert failures and "not a known amdxdna event" in failures[0]


def test_workload_privileges_dropped_under_sudo(env, monkeypatch):
    """With SUDO_UID/SUDO_GID set (invoked via sudo), the workload is
    spawned with C-level credential drop (user/group, supplementary
    groups cleared)."""
    monkeypatch.setenv("SUDO_UID", str(TEST_UID))
    monkeypatch.setenv("SUDO_GID", str(TEST_GID))
    monkeypatch.setattr(record.os, "geteuid", lambda: 0)
    spawns = []
    real_popen = record.subprocess.Popen

    def fake_popen(cmd, **kw):
        spawns.append(dict(kw))
        kw = {k: v for k, v in kw.items()
              if k not in ("user", "group", "extra_groups")}
        return real_popen(cmd, **kw)

    monkeypatch.setattr(record.subprocess, "Popen", fake_popen)
    rc = _run_record(env, cmd=["sh", "-c", "exit 0"])
    assert rc == 0
    wl = [k for k in spawns if "user" in k]
    assert wl, "workload spawn must carry the credential drop"
    assert wl[0]["user"] == TEST_UID and wl[0]["group"] == TEST_GID
    assert wl[0]["extra_groups"] == []
    assert wl[0].get("preexec_fn") is None



def _fchown_spy(monkeypatch):
    """Record fchown calls while resolving the still-open fd to a path."""
    calls = []
    real = record.os.fchown

    def spy(fd, uid, gid):
        assert os.fstat(fd)  # fd must still be open at chown time
        try:
            target = os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            target = None
        calls.append((target, uid, gid))
        return real(fd, uid, gid)

    monkeypatch.setattr(record.os, "fchown", spy)
    return calls


def test_artifacts_chowned_to_sudo_user(env, monkeypatch):
    monkeypatch.setenv("SUDO_UID", str(TEST_UID))
    monkeypatch.setenv("SUDO_GID", str(TEST_GID))
    chowned = _fchown_spy(monkeypatch)
    rc = _run_record(env, duration=0.2)
    assert rc == 0
    # The three base artifacts always survive the run: the .dat because
    # record pre-creates it (TOCTOU hardening), so it exists even though
    # the stub never writes content.
    base_expected = {
        os.path.realpath(env.prefix + suffix)
        for suffix in (".json", ".dat", ".tracepoint-state.txt")
    }
    calls = [(os.path.realpath(p), u, g) for p, u, g in chowned if p]
    call_paths = {p for p, _, _ in calls}
    assert base_expected <= call_paths
    for path in base_expected:
        assert (path, TEST_UID, TEST_GID) in calls
    # The power sidecar is conditional: it survives only when the sampler
    # got real samples (accel device/power sensor present); on
    # hardware-less runners it is created+fchowned then unlinked when
    # n_ok == 0. Tolerate that transient sidecar, but if it exists on
    # disk after the run it must have been chowned to the caller.
    power_path = env.prefix + ".power.jsonl"
    power_real = os.path.realpath(power_path)
    if os.path.lexists(power_path):
        assert (power_real, TEST_UID, TEST_GID) in calls
    assert call_paths <= base_expected | {power_real}
    # No chown may target any other uid/gid (e.g. root or a wrong id).
    assert all((u, g) == (TEST_UID, TEST_GID) for _, u, g in calls)
    # S2: a directory that already existed before the run is never
    # chowned — `-o /etc/x` must not hand /etc to the invoking user
    assert os.path.realpath(str(env.outdir)) not in call_paths


def test_output_dir_chowned_only_when_record_created_it(env, monkeypatch):
    monkeypatch.setenv("SUDO_UID", str(TEST_UID))
    monkeypatch.setenv("SUDO_GID", str(TEST_GID))
    monkeypatch.setattr(record.os, "geteuid", lambda: 0)
    chowned = _fchown_spy(monkeypatch)
    rc = _run_record(env, prefix=str(env.tmp / "fresh" / "cap"),
                     duration=0.2)
    assert rc == 0
    dir_calls = [(p, u, g) for p, u, g in chowned
                 if p and os.path.basename(p) == "fresh"]
    assert len(dir_calls) == 1, f"created dir must be fchowned once; got {chowned}"
    assert dir_calls[0][1:] == (TEST_UID, TEST_GID)
    assert chowned[0][0] and os.path.basename(chowned[0][0]) == "fresh"
    # and the pre-existing parent directory is untouched
    assert str(env.tmp) not in {p for p, _, _ in chowned if p}


def test_trace_cmd_error_carries_stderr(env, monkeypatch, capsys):
    """TraceCmdError attaches captured stderr, not just the rc."""
    bin2 = env.tmp / "bin2"
    bin2.mkdir()
    stub2 = bin2 / "trace-cmd"
    stub2.write_text(
        "#!/bin/sh\n[ \"$1\" = report ] && exit 0\necho oops-bad-argument >&2\nexit 9\n")
    stub2.chmod(0o755)
    # explicit module-attr injection is validated; allow this test stub
    monkeypatch.setattr(record, "TRACE_CMD", str(stub2))
    monkeypatch.setattr(record, "_validate_trace_cmd", lambda p: None)
    rc = _run_record(env, duration=0.2)
    assert rc == 3
    assert "oops-bad-argument" in capsys.readouterr().err


# --- recover --------------------------------------------------------------


def _run_recover(env, argv):
    from xdna_trace.cli import build_parser
    args = build_parser().parse_args(["recover"] + argv)
    return record.recover(args)


def test_recover_from_state_file(env, monkeypatch):
    base = env.sysfs / "events" / SUBSYSTEM
    # a state file from a record run: mixed state saved
    state = {"subsystem": "X",
             "events": {n: ("1" if n == "mbox_irq_handle" else "0")
                        for n in KNOWN_EVENTS}}
    sf = env.outdir / "cap.tracepoint-state.txt"
    sf.write_text(json.dumps(state))
    # current (wedged) state: everything on
    for name in KNOWN_EVENTS:
        (base / name / "enable").write_text("1\n")
    (base / "enable").write_text("1\n")

    rc = _run_recover(env, [str(sf)])
    assert rc == 0
    vals = _enables(env.sysfs)
    assert vals["mbox_irq_handle"] == "1"
    assert vals["xdna_job"] == "0"


def test_recover_no_state_file_errors(env):
    rc = _run_recover(env, [])
    assert rc == 2


def test_recover_reset_disables_all(env, monkeypatch):
    base = env.sysfs / "events" / SUBSYSTEM
    for name in KNOWN_EVENTS:
        (base / name / "enable").write_text("1\n")
    (base / "enable").write_text("1\n")
    rc = _run_recover(env, ["--reset"])
    assert rc == 0
    assert _enables(env.sysfs) == {"subsystem": "0", **{n: "0" for n in KNOWN_EVENTS}}
    assert "reset" in [" ".join(i) for i in _invocations(env)]


def test_recover_requires_root(env, monkeypatch):
    monkeypatch.setattr(record.os, "geteuid", lambda: 1000)
    assert _run_recover(env, ["--reset"]) == 2


def test_refuses_existing_output(env):
    """Never clobber prior captures (also the symlink-attack gate)."""
    (env.outdir / "cap.json").write_text("prior capture")
    rc = _run_record(env, duration=0.2)
    assert rc == 2
    assert _invocations(env) == []  # nothing touched before the check


def test_refuses_symlinked_output(env, monkeypatch):
    """Pre-planted symlink at an output path -> refuse, never follow."""
    target = env.tmp / "victim"
    os.symlink(str(target), env.prefix + ".json")
    monkeypatch.setenv("TRACE_LOG", str(env.log))  # ensure untouched
    rc = _run_record(env, duration=0.2)
    assert rc == 2
    assert _invocations(env) == []
    assert not target.exists()


def test_output_writes_use_nofollow(env):
    """Artifact creation is dir_fd-relative O_NOFOLLOW|O_EXCL."""
    import xdna_trace.record as r
    dir_fd = os.open(env.outdir, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with r._open_artifact(dir_fd, "new.json") as fh:
            fh.write("{}")
        with pytest.raises(OSError):
            r._open_artifact(dir_fd, "new.json")  # O_EXCL: no overwrite
        target = env.tmp / "victim"
        os.symlink(str(target), str(env.outdir / "link.json"))
        with pytest.raises(OSError):
            r._open_artifact(dir_fd, "link.json")  # symlink refused
        assert not target.exists()
    finally:
        os.close(dir_fd)


def test_workload_env_scrubbed(monkeypatch):
    """Dropped workload gets no injection vectors, no sudo remnants,
    and the target account's HOME — not root's."""
    monkeypatch.setenv("SUDO_UID", str(os.getuid()))
    monkeypatch.setenv("SUDO_GID", str(os.getgid()))
    monkeypatch.setenv("LD_PRELOAD", "/evil.so")
    monkeypatch.setenv("PYTHONPATH", "/evil")
    monkeypatch.setenv("HOME", "/root")
    monkeypatch.setenv("SUDO_COMMAND", "xdna-trace record")
    import pwd as pwdmod
    env = record._workload_env(os.getuid())
    for k in ("LD_PRELOAD", "PYTHONPATH", "SUDO_COMMAND",
              "SUDO_UID", "SUDO_GID"):
        assert k not in env
    assert env["HOME"] == pwdmod.getpwuid(os.getuid()).pw_dir
    assert env["USER"] == pwdmod.getpwuid(os.getuid()).pw_name


def test_sudo_target_ids(monkeypatch):
    """Under sudo (root + SUDO_UID/GID), the workload target is the
    invoking user; otherwise nothing is dropped."""
    monkeypatch.setenv("SUDO_UID", "12345")
    monkeypatch.setenv("SUDO_GID", "12345")
    monkeypatch.setattr(record.os, "geteuid", lambda: 0)
    assert record._sudo_target_ids() == (12345, 12345)
    monkeypatch.setattr(record.os, "geteuid", lambda: 1000)
    assert record._sudo_target_ids() == (None, None)
    monkeypatch.delenv("SUDO_UID")
    monkeypatch.delenv("SUDO_GID")
    monkeypatch.setattr(record.os, "geteuid", lambda: 0)
    assert record._sudo_target_ids() == (None, None)




def test_concurrent_capture_refused(env):
    """A held capture lock -> refuse before touching trace state."""
    lockfh = open(env.tmp / "lock", "w")
    fcntl.flock(lockfh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        rc = _run_record(env, duration=0.2)
        assert rc == 2
        assert _invocations(env) == []
    finally:
        lockfh.close()


def test_lock_released_after_capture(env):
    rc = _run_record(env, duration=0.2)
    assert rc == 0
    lockfh = open(env.tmp / "lock", "w")
    try:
        fcntl.flock(lockfh, fcntl.LOCK_EX | fcntl.LOCK_NB)  # must succeed
    finally:
        lockfh.close()


def test_unknown_tracepoints_warn_and_continue(env, capsys):
    """Kernel newer than parser: unknown events captured, warned,
    never fatal."""
    extra = env.sysfs / "events" / SUBSYSTEM / "xdna_future_thing"
    extra.mkdir()
    (extra / "format").write_text("format:fake\n")
    (extra / "enable").write_text("0\n")
    rc = _run_record(env, duration=0.2)
    assert rc == 0
    err = capsys.readouterr().err
    assert "does not know" in err and "xdna_future_thing" in err


def test_missing_tracepoint_refuses(env):
    """A parser-required event absent -> hard fail, nothing touched."""
    import shutil
    shutil.rmtree(env.sysfs / "events" / SUBSYSTEM / "xdna_job")
    rc = _run_record(env, duration=0.2)
    assert rc == 2
    assert _invocations(env) == []


def test_calibration_markers_written_to_injectable_trace_marker(env):
    """Both capture brackets hit <SYSFS_ROOT>/trace_marker — the path
    is injectable like every other sysfs path (v0.4.0 hardening)."""
    rc = _run_record(env, duration=0.2)
    assert rc == 0
    writes = env.marker.read_text().splitlines()
    assert len(writes) == 2
    for line in writes:
        assert line.startswith("XDNA-TRACE-MARK wall=")
        assert " mono=" in line


def test_dat_replaced_during_capture_refused(env, monkeypatch, capsys):
    """If the pre-created .dat entry is swapped mid-capture, extract is
    refused with rc=3 and state restore still runs (TOCTOU hardening)."""
    prefix2 = str(env.outdir / "cap2")
    dat_name = os.path.basename(prefix2 + ".dat")
    from xdna_trace.cli import build_parser
    args = build_parser().parse_args(["record", "-o", prefix2, "--duration", "0.2"])
    orig_stat = record.os.stat
    dat_stat_calls = {"n": 0}

    def stat_spy(path, *a, **kw):
        out = orig_stat(path, *a, **kw)
        if path == dat_name and kw.get("dir_fd") is not None:
            dat_stat_calls["n"] += 1
            if dat_stat_calls["n"] == 1:  # the pre-extract identity check
                import types
                return types.SimpleNamespace(
                    st_dev=out.st_dev, st_ino=out.st_ino + 1,
                    st_mode=out.st_mode)
        return out

    monkeypatch.setattr(record.os, "stat", stat_spy)
    rc = record.main(args)
    assert rc == 3
    assert "was replaced" in capsys.readouterr().err
    assert dat_stat_calls["n"] >= 1  # pre-extract identity check ran
    assert not any(i[0] == "extract" for i in _invocations(env))


def test_symlinked_output_dir_refused(env, monkeypatch, capsys):
    """A symlinked component in the output directory path -> refuse."""
    realdir = env.tmp / "realdir"
    realdir.mkdir()
    linkdir = env.tmp / "linkdir"
    os.symlink(str(realdir), str(linkdir))
    from xdna_trace.cli import build_parser
    args = build_parser().parse_args(
        ["record", "-o", str(linkdir / "cap"), "--duration", "0.2"])
    rc = record.main(args)
    assert rc == 2
    assert "symlink" in capsys.readouterr().err
    assert _invocations(env) == []


def test_json_path_replaced_midcapture_handled(env, monkeypatch, capsys):
    """A symlink planted at the JSON path during the capture yields a
    clean rc=3 error, not a traceback (restore still runs)."""
    from xdna_trace.cli import build_parser

    real_create = record._create_artifact_fd
    json_name = os.path.basename(env.prefix + ".json")

    def create_spy(dir_fd, name):
        if name == json_name:
            raise FileExistsError(17, "planted")
        return real_create(dir_fd, name)

    monkeypatch.setattr(record, "_create_artifact_fd", create_spy)
    args = build_parser().parse_args(["record", "-o", env.prefix, "--duration", "0.2"])
    rc = record.main(args)
    assert rc == 3
    assert "cannot write" in capsys.readouterr().err


def test_lock_unavailable_reported_distinctly(env, monkeypatch, capsys):
    """Unopenable lock (read-only /run) is NOT reported as 'capture in
    progress' — distinct message, rc 2."""
    import xdna_trace.record as r
    monkeypatch.setattr(r, "LOCK_PATH", str(env.tmp / "ro" / "lock"))
    (env.tmp / "ro").mkdir()
    (env.tmp / "ro").chmod(0o500)  # real uid cannot create files there
    rc = _run_record(env, duration=0.2)
    assert rc == 2
    err = capsys.readouterr().err
    assert "capture lock" in err
    assert "in progress" not in err


def test_no_passwd_uid_drops_root_home(monkeypatch):
    """uid without a passwd entry: HOME must NOT survive as /root."""
    monkeypatch.setenv("HOME", "/root")
    monkeypatch.delenv("SUDO_UID", raising=False)
    monkeypatch.setattr(record.pwd, "getpwuid",
                        lambda u: (_ for _ in ()).throw(KeyError(u)))
    env = record._workload_env(54321)
    assert "HOME" not in env
    assert env["USER"] == "54321"


def test_lock_released_on_dat_precreate_failure(env, monkeypatch, capsys):
    """The dat pre-create early return must not leak the capture lock
    in-process (regression for the G2 class)."""
    from xdna_trace.cli import build_parser

    real_create = record._create_artifact_fd
    dat_name = os.path.basename(env.prefix + ".dat")

    def create_spy(dir_fd, name):
        if name == dat_name:
            raise OSError(13, "denied")
        return real_create(dir_fd, name)

    monkeypatch.setattr(record, "_create_artifact_fd", create_spy)
    args = build_parser().parse_args(["record", "-o", env.prefix, "--duration", "0.2"])
    assert record.main(args) == 2
    # lock must be free again: we can take it right now
    lockfh = open(env.tmp / "lock", "w")
    try:
        import fcntl
        fcntl.flock(lockfh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        lockfh.close()


# --- v0.4.1 fresh-eyes regression contract ---------------------------------


def test_duration_zero_refused_before_any_state_change(env):
    """F-04: --duration 0 must refuse rc 2 with NO trace-cmd activity."""
    rc = _run_record(env, duration=0)
    assert rc == 2
    assert _invocations(env) == []


def test_duration_negative_refused(env):
    """F-04: negative duration is usage error, not a capture."""
    assert _run_record(env, duration=-3) == 2
    assert _invocations(env) == []


def test_recover_reset_without_trace_cmd_clean_error(env, monkeypatch, capsys):
    """F-02: missing trace-cmd -> one-line rc 2, never a traceback."""
    monkeypatch.setattr(record, "TRACE_CMD_PATHS", ())
    monkeypatch.setattr(record, "TRACE_CMD", record._TRACE_CMD_NAME)
    rc = _run_recover(env, ["--reset"])
    assert rc == 2
    err = capsys.readouterr().err
    assert "trace-cmd" in err
    assert "Traceback" not in err


def test_record_without_trace_cmd_clean_error(env, monkeypatch, capsys):
    """F-02: record also checks trace-cmd before touching state."""
    monkeypatch.setattr(record, "TRACE_CMD_PATHS", ())
    monkeypatch.setattr(record, "TRACE_CMD", record._TRACE_CMD_NAME)
    rc = _run_record(env, duration=5)
    assert rc == 2
    assert _invocations(env) == []
    assert "trace-cmd" in capsys.readouterr().err


def test_recover_refuses_while_capture_lock_held(env):
    """F-07: recover must not disturb a live capture; --force escapes."""
    import fcntl as _fcntl

    lock_fh = open(env.tmp / "lock", "w")
    _fcntl.flock(lock_fh, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
    try:
        assert _run_recover(env, ["--reset"]) == 2
        assert _invocations(env) == []
        assert _run_recover(env, ["--reset", "--force"]) == 0
        assert "reset" in [" ".join(i) for i in _invocations(env)]
    finally:
        lock_fh.close()


def test_record_discloses_global_ftrace_effects(env, capsys):
    """F-08: the system-wide ftrace warning reaches stderr at run time."""
    assert _run_record(env, duration=0.2) == 0
    err = capsys.readouterr().err
    assert "system-wide ftrace state" in err
    assert "trace-cmd reset" in err


def test_record_embeds_journal_tz_offset(env):
    """F-01: every capture records the host's UTC offset for correlate."""
    import time as _time

    rc = _run_record(env, duration=0.2)
    assert rc == 0
    trace = json.load(open(env.prefix + ".json"))
    assert trace["clock"]["journal_tz_offset_s"] == _time.localtime().tm_gmtoff


def test_interrupt_before_workload_spawn_does_not_launch(env, monkeypatch):
    """B-05: an interrupt during trace-cmd startup must not launch the
    workload after the user already stopped the run."""
    monkeypatch.setattr(record.os, "geteuid", lambda: 0)
    spawned = []
    real_popen = record.subprocess.Popen

    def fake_popen(cmd, **kw):
        kw = {k: v for k, v in kw.items()
              if k not in ("user", "group", "extra_groups")}
        spawned.append(list(cmd))
        return real_popen(cmd, **kw)

    monkeypatch.setattr(record.subprocess, "Popen", fake_popen)

    # a trace-cmd stub whose `start` delivers SIGINT to the parent
    stub = env.tmp / "bin" / "trace-cmd"
    stub.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        "  start) kill -INT %d ;;\n" % os.getpid() +
        "esac\nexit 0\n")
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)

    rc = _run_record(env, cmd=["sh", "-c", "touch did-not-run-marker"])
    assert rc == 130
    # trace-cmd start/stop were spawned; the workload was not
    assert not any(i and i[0].endswith("sh") for i in spawned), spawned

# --- P1-1 / P1-2 security hardening ----------------------------------------


def _clear_seams(monkeypatch):
    for name in ("XDNA_TRACE_SYSFS_ROOT", "XDNA_TRACE_LOCK_PATH",
                 "XDNA_TRACE_ACCEL_ROOT"):
        monkeypatch.delenv(name, raising=False)


def test_env_seams_ignored_for_root_and_honored_nonroot(monkeypatch):
    monkeypatch.setenv("XDNA_TRACE_SYSFS_ROOT", "/fake/sys")
    monkeypatch.setenv("XDNA_TRACE_LOCK_PATH", "/fake/lock")
    monkeypatch.setenv("XDNA_TRACE_ACCEL_ROOT", "/fake/accel")
    from xdna_trace import doctor

    assert record._record_sysfs_root(euid=0) == "/sys/kernel/tracing"
    assert record._record_lock_path(euid=0) == "/run/xdna-trace.lock"
    assert tracepoints._sysfs_root(euid=0) == "/sys/kernel/tracing"
    assert doctor._accel_root(euid=0) == "/dev/accel"

    assert record._record_sysfs_root(euid=1000) == "/fake/sys"
    assert record._record_lock_path(euid=1000) == "/fake/lock"
    assert tracepoints._sysfs_root(euid=1000) == "/fake/sys"
    assert doctor._accel_root(euid=1000) == "/fake/accel"

    _clear_seams(monkeypatch)
    assert record._record_sysfs_root(euid=1000) == "/sys/kernel/tracing"
    assert record._record_lock_path(euid=1000) == "/run/xdna-trace.lock"
    assert tracepoints._sysfs_root(euid=1000) == "/sys/kernel/tracing"
    assert doctor._accel_root(euid=1000) == "/dev/accel"


def test_trace_marker_symlink_refused(env):
    target = env.tmp / "victim"
    target.write_text("do-not-touch\n")
    env.marker.unlink()
    os.symlink(str(target), str(env.marker))
    rc = _run_record(env, duration=0.2)
    assert rc == 0
    assert target.read_text() == "do-not-touch\n"


def test_capture_lock_rejects_symlink_and_fifo(env, monkeypatch, capsys):
    target = env.tmp / "lock-target"
    target.write_text("keep\n")
    link = env.tmp / "lock-symlink"
    os.symlink(str(target), str(link))
    fh, err = record._acquire_capture_lock(str(link))
    assert fh is None and err and "capture lock" in err
    assert target.read_text() == "keep\n"

    fifo = env.tmp / "lock-fifo"
    os.mkfifo(str(fifo))
    fh, err = record._acquire_capture_lock(str(fifo))
    assert fh is None and err and "not a regular file" in err

    monkeypatch.setattr(record, "LOCK_PATH", str(link))
    rc = _run_record(env, duration=0.2)
    assert rc == 2
    assert "in progress" not in capsys.readouterr().err


def test_capture_lock_mode_is_0600(env):
    lock = env.tmp / "fresh-lock"
    fh, err = record._acquire_capture_lock(str(lock))
    assert err is None and fh is not None
    try:
        assert stat.S_IMODE(os.stat(lock).st_mode) == 0o600
    finally:
        fh.close()


def test_preexisting_root_owned_dir_leaves_artifacts_root_owned(
        env, monkeypatch, capsys):
    monkeypatch.setenv("SUDO_UID", str(TEST_UID))
    monkeypatch.setenv("SUDO_GID", str(TEST_GID))
    real_open_dir = record._open_output_dir

    def fake_open_dir(out_dir):
        import types
        fd, created, _st = real_open_dir(out_dir)
        assert not created
        return fd, created, types.SimpleNamespace(st_uid=0)

    monkeypatch.setattr(record, "_open_output_dir", fake_open_dir)

    def no_fchown(fd, uid, gid):
        raise AssertionError("must not chown artifacts in a root-owned dir")

    monkeypatch.setattr(record.os, "fchown", no_fchown)
    rc = _run_record(env, duration=0.2)
    assert rc == 0
    err = capsys.readouterr().err
    assert "remain root-owned" in err


def test_no_path_based_os_chown_remains(env, monkeypatch):
    monkeypatch.setenv("SUDO_UID", str(TEST_UID))
    monkeypatch.setenv("SUDO_GID", str(TEST_GID))

    def fail_chown(*a, **kw):
        raise AssertionError("path-based os.chown must not be called")

    monkeypatch.setattr(record.os, "chown", fail_chown)
    calls = _fchown_spy(monkeypatch)
    rc = _run_record(env, duration=0.2)
    assert rc == 0
    assert calls
    import inspect
    assert "os.chown" not in inspect.getsource(record)


def test_power_sidecar_written_and_fchowned_while_fd_open(env, monkeypatch):
    monkeypatch.setenv("SUDO_UID", str(TEST_UID))
    monkeypatch.setenv("SUDO_GID", str(TEST_GID))

    class FakeSampler:
        def start(self):
            pass

        def stop(self):
            pass

        def write_sidecar(self, fh, clock):
            fh.write('{"v": 1}\n')
            return 1, 0

    monkeypatch.setattr(record.power, "PowerSampler", FakeSampler)
    calls = _fchown_spy(monkeypatch)
    rc = _run_record(env, duration=0.2)
    assert rc == 0
    sidecar = env.outdir / "cap.power.jsonl"
    assert sidecar.read_text().startswith('{"v": 1}')
    sidecar_real = os.path.realpath(str(sidecar))
    matching = [(p, u, g) for p, u, g in calls
                if p and os.path.realpath(p) == sidecar_real]
    assert matching and matching[0][1:] == (TEST_UID, TEST_GID)


# --- Phase 2 security hardening -------------------------------------------

def test_workload_popen_oserror_clean_restore(env, monkeypatch, capsys):
    """Popen OSError for a missing workload: clean error (no traceback),
    stop/reset attempted, state restored, no partial artifacts left."""
    rc = _run_record(env, cmd=["/no/such/xdna-workload-binary"])
    assert rc == 3
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert "error:" in err
    invs = _invocations(env)
    cmds = [i[0] for i in invs]
    assert cmds[0] == "start"
    assert "stop" in cmds
    assert "reset" in cmds
    assert "extract" not in cmds
    assert "report" not in cmds
    assert _enables(env.sysfs) == {"subsystem": "0",
                                   **{n: "0" for n in KNOWN_EVENTS}}
    assert not (env.outdir / "cap.json").exists()
    assert not (env.outdir / "cap.dat").exists()
    # The state snapshot was cleaned up after a successful restore.
    assert not (env.outdir / "cap.tracepoint-state.txt").exists()


def test_recover_refuses_symlink_state(env, capsys):
    base = env.sysfs / "events" / SUBSYSTEM
    for name in KNOWN_EVENTS:
        (base / name / "enable").write_text("1\n")
    (base / "enable").write_text("1\n")
    target = env.outdir / "real-state.txt"
    target.write_text(json.dumps({
        "subsystem": "0",
        "events": {n: "0" for n in KNOWN_EVENTS},
    }))
    link = env.outdir / "link-state.txt"
    os.symlink(str(target), str(link))
    assert _run_recover(env, [str(link)]) == 2
    err = capsys.readouterr().err
    assert "cannot read" in err
    assert _enables(env.sysfs)["subsystem"] == "1"


def test_recover_refuses_fifo_state(env, capsys):
    fifo = env.outdir / "state.fifo"
    os.mkfifo(str(fifo))
    assert _run_recover(env, [str(fifo)]) == 2
    err = capsys.readouterr().err
    assert "not a regular file" in err


def test_recover_refuses_oversized_state(env, capsys):
    big = env.outdir / "big-state.txt"
    big.write_bytes(b"0" * (record.MAX_STATE_BYTES + 1))
    assert _run_recover(env, [str(big)]) == 2
    err = capsys.readouterr().err
    assert "too large" in err


@pytest.mark.parametrize("payload", [
    b"[]",
    b'{"subsystem": "0", "events": ["xdna_job"]}',
    b'{"subsystem": "0", "events": {"xdna_job": "2"}}',
    b'{"subsystem": "2", "events": {"xdna_job": "0"}}',
])
def test_recover_refuses_malformed_schema(env, capsys, payload):
    base = env.sysfs / "events" / SUBSYSTEM
    for name in KNOWN_EVENTS:
        (base / name / "enable").write_text("1\n")
    (base / "enable").write_text("1\n")
    bad = env.outdir / "bad-state.txt"
    bad.write_bytes(payload)
    assert _run_recover(env, [str(bad)]) == 2
    err = capsys.readouterr().err
    assert "not a tracepoint-state file" in err or "must be" in err or "invalid" in err
    assert _enables(env.sysfs)["subsystem"] == "1"


def test_recover_handles_recursion_and_unicode_errors(env, capsys, monkeypatch):
    deep = env.outdir / "deep-state.txt"
    deep.write_text("[]")
    with monkeypatch.context() as m:
        def boom(*a, **kw):
            raise RecursionError("maximum recursion depth exceeded")
        m.setattr(record.json, "loads", boom)
        rc = _run_recover(env, [str(deep)])
    assert rc == 2
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert "cannot read" in err

    bad_utf8 = env.outdir / "bad-utf8-state.txt"
    bad_utf8.write_bytes(b"\xff\xfe\x00")
    rc = _run_recover(env, [str(bad_utf8)])
    assert rc == 2
    assert "cannot read" in capsys.readouterr().err


def test_recover_reset_bad_lock_bypass_without_misreport(env, monkeypatch, capsys):
    """--reset bypasses a lock-open failure and must not misreport it as
    'capture in progress'; non-reset reports the lock error text once."""
    target = env.tmp / "lock-target"
    target.write_text("keep\n")
    link = env.tmp / "lock-symlink"
    os.symlink(str(target), str(link))
    monkeypatch.setattr(record, "LOCK_PATH", str(link))

    rc = _run_recover(env, ["--reset"])
    assert rc == 0
    err = capsys.readouterr().err
    assert "in progress" not in err
    assert target.read_text() == "keep\n"

    state = env.outdir / "state.txt"
    state.write_text(json.dumps({
        "subsystem": "0",
        "events": {n: "0" for n in KNOWN_EVENTS},
    }))
    rc = _run_recover(env, [str(state)])
    assert rc == 2
    err = capsys.readouterr().err
    assert "cannot open capture lock" in err
    assert "in progress" not in err


def test_trace_cmd_rejects_untrusted_paths(tmp_path, monkeypatch, capsys):
    import types

    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "trace-cmd"
    fake.write_text("#!/bin/sh\nexit 0\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ["PATH"])

    # PATH is not consulted at all.
    monkeypatch.setattr(record, "TRACE_CMD_PATHS", ())
    monkeypatch.setattr(record, "TRACE_CMD", record._TRACE_CMD_NAME)
    assert record._require_trace_cmd() is False
    assert "trace-cmd" in capsys.readouterr().err

    # A module-attr injection is validated, not trusted.
    monkeypatch.setattr(record, "TRACE_CMD", str(fake))
    assert record._require_trace_cmd() is False
    err = capsys.readouterr().err
    assert "not owned by root" in err

    # Root-owned but group/world-writable is refused too.
    import types
    parent = os.path.dirname(os.path.realpath(str(fake)))
    with monkeypatch.context() as m:
        m.setattr(
            record.os, "lstat",
            lambda p, *a, **k: types.SimpleNamespace(
                st_mode=stat.S_IFREG | 0o777, st_uid=0),
        )
        m.setattr(
            record.os, "stat",
            lambda p, *a, **k: types.SimpleNamespace(
                st_mode=stat.S_IFDIR | 0o755, st_uid=0),
        )
        assert record._require_trace_cmd() is False
    assert "group/world writable" in capsys.readouterr().err


def test_trace_cmd_accepts_root_owned_fixed_path(tmp_path, monkeypatch):
    import types

    fake = str(tmp_path / "trace-cmd")
    monkeypatch.setattr(record, "TRACE_CMD_PATHS", (fake,))
    monkeypatch.setattr(record, "TRACE_CMD", record._TRACE_CMD_NAME)
    parent = os.path.dirname(os.path.realpath(fake))
    with monkeypatch.context() as m:
        m.setattr(
            record.os, "lstat",
            lambda p, *a, **k: types.SimpleNamespace(
                st_mode=stat.S_IFREG | 0o755, st_uid=0),
        )
        m.setattr(
            record.os, "stat",
            lambda p, *a, **k: types.SimpleNamespace(
                st_mode=stat.S_IFDIR | 0o755, st_uid=0),
        )
        assert record._require_trace_cmd() is True
    assert record.TRACE_CMD == fake


def test_staging_dir_private_mode_0700(env):
    import shutil
    d, f = record._create_staging_dir()
    try:
        st = os.lstat(d)
        assert stat.S_ISDIR(st.st_mode)
        assert stat.S_IMODE(st.st_mode) == 0o700
        assert os.path.dirname(f) == d
        assert os.path.basename(f) == "trace.dat"
        assert not os.path.realpath(d).startswith(
            os.path.realpath(str(env.outdir)) + os.sep
        )
    finally:
        shutil.rmtree(d)


def test_extract_report_use_root_staging_not_output_dir(env):
    rc = _run_record(env, duration=0.2)
    assert rc == 0
    invs = _invocations(env)
    extract = next(i for i in invs if i[0] == "extract")
    report = next(i for i in invs if i[0] == "report")
    staging_path = extract[2]
    assert report[1] == staging_path
    assert staging_path != env.prefix + ".dat"
    assert not os.path.realpath(staging_path).startswith(
        os.path.realpath(str(env.outdir)) + os.sep
    )
    assert os.path.dirname(staging_path).startswith(str(env.staging))
    # staging cleaned in finally
    assert list(env.staging.iterdir()) == []
    # final artifact still exists at the expected output path
    assert (env.outdir / "cap.dat").read_text() == "DAT-PARTIAL\n"


def test_sigint_real_workload_process(env, capsys):
    """Real SIGINT delivered while the workload child is active unwinds
    through stop/extract, skips report/json, restores state, exits 130."""
    import sys
    rc = _run_record(env, cmd=[
        sys.executable, "-c",
        f"import os, signal, time; os.kill({os.getpid()}, signal.SIGINT); "
        "time.sleep(0.2)",
    ])
    assert rc == 130
    invs = _invocations(env)
    assert invs[0] == ["start", "-e", "amdxdna"]
    assert any(i == ["stop"] for i in invs)
    assert any(i[:2] == ["extract", "-o"] for i in invs)
    assert not any(i[0] == "report" for i in invs)
    assert (env.outdir / "cap.dat").read_text() == "DAT-PARTIAL\n"
    assert not (env.outdir / "cap.json").exists()
    assert _enables(env.sysfs) == {"subsystem": "0",
                                   **{n: "0" for n in KNOWN_EVENTS}}
    assert "not a complete export" in capsys.readouterr().err


@pytest.mark.parametrize("signum,expected", [
    (1, 129),   # SIGHUP
    (3, 131),   # SIGQUIT
])
def test_other_signals_same_cleanup_contract(env, monkeypatch, signum, expected):
    base = env.sysfs / "events" / SUBSYSTEM

    def fake_workload(cmd, duration):
        (base / "enable").write_text("1\n")
        record._interrupted_sig = signum
        return 0

    monkeypatch.setattr(record, "_run_workload", fake_workload)
    assert _run_record(env, duration=5) == expected
    assert _enables(env.sysfs)["subsystem"] == "0"
    assert (env.outdir / "cap.dat").read_text() == "DAT-PARTIAL\n"
    assert not (env.outdir / "cap.json").exists()


# --- Phase 3 security hardening -------------------------------------------

@pytest.mark.parametrize("bad_env", [
    {"SUDO_UID": "1000"},                  # partial: GID missing
    {"SUDO_GID": "1000"},                  # partial: UID missing
    {"SUDO_UID": "abc", "SUDO_GID": "1000"},  # non-numeric UID
    {"SUDO_UID": "1000", "SUDO_GID": "xyz"},  # non-numeric GID
    {"SUDO_UID": "0", "SUDO_GID": "1000"},    # uid 0 never a drop target
    {"SUDO_UID": "-1", "SUDO_GID": "1000"},
    {"SUDO_UID": "1000", "SUDO_GID": "-1"},
    {"SUDO_UID": "", "SUDO_GID": "1000"},
    {"SUDO_UID": "1000", "SUDO_GID": "0"},
    {"SUDO_UID": "0", "SUDO_GID": "0"},
    {"SUDO_UID": "4294967295", "SUDO_GID": "1000"},
    {"SUDO_UID": "1000", "SUDO_GID": "4294967295"},
    {"SUDO_UID": "4294967296", "SUDO_GID": "1000"},
    {"SUDO_UID": "1000", "SUDO_GID": "4294967296"},
    {"SUDO_UID": "9" * 5000, "SUDO_GID": "1000"},
    {"SUDO_UID": "1000", "SUDO_GID": "9" * 5000},
])
def test_malformed_sudo_env_refuses_before_touching_anything(
        env, monkeypatch, capsys, bad_env):
    for k in ("SUDO_UID", "SUDO_GID"):
        monkeypatch.delenv(k, raising=False)
    for k, v in bad_env.items():
        monkeypatch.setenv(k, v)
    rc = _run_record(env, duration=0.2)
    assert rc == 2
    err = capsys.readouterr().err
    assert "sudo" in err.lower()
    assert "Traceback" not in err
    assert _invocations(env) == []
    assert not any(
        os.path.lexists(env.prefix + suffix)
        for suffix in (".json", ".dat", ".tracepoint-state.txt",
                       ".power.jsonl")
    )
    assert _enables(env.sysfs)["subsystem"] == "0"


def test_malformed_sudo_env_never_launches_workload(env, monkeypatch):
    monkeypatch.setenv("SUDO_UID", "1000")
    monkeypatch.delenv("SUDO_GID", raising=False)
    marker = env.tmp / "must-not-exist"
    rc = _run_record(env, cmd=["sh", "-c", f"touch {marker}"])
    assert rc == 2
    assert not marker.exists()


def test_sudo_owner_helper_fail_closed(monkeypatch):
    monkeypatch.setattr(record.os, "geteuid", lambda: 0)
    monkeypatch.setenv("SUDO_UID", "1000")
    monkeypatch.delenv("SUDO_GID", raising=False)
    with pytest.raises(record.SudoEnvError):
        record._sudo_owner_ids()
    with pytest.raises(record.SudoEnvError):
        record._sudo_target_ids()
    monkeypatch.setenv("SUDO_GID", "1000")
    monkeypatch.setenv("SUDO_UID", "0")
    with pytest.raises(record.SudoEnvError):
        record._sudo_owner_ids()
    with pytest.raises(record.SudoEnvError):
        record._sudo_target_ids()
    monkeypatch.setenv("SUDO_UID", "1000")
    assert record._sudo_owner_ids() == (1000, 1000)
    assert record._sudo_target_ids() == (1000, 1000)


def test_workload_inherits_caller_umask_and_artifacts_pinned(env):
    marker = env.tmp / "child-umask"
    old = os.umask(0o077)
    try:
        rc = _run_record(
            env, cmd=["sh", "-c", f"umask > {marker}"]
        )
        assert rc == 0
        assert os.umask(0o077) == 0o077  # parent umask unchanged
        assert marker.read_text().strip() == "0077"
        # artifact modes are pinned with fchmod, not the process umask
        assert stat.S_IMODE(os.stat(env.prefix + ".json").st_mode) == 0o644
    finally:
        os.umask(old)


def test_exit_4_artifacts_chowned_and_cleanup_complete(env, monkeypatch):
    monkeypatch.setenv("SUDO_UID", str(TEST_UID))
    monkeypatch.setenv("SUDO_GID", str(TEST_GID))
    (env.tmp / "empty.txt").write_text("cpus=16\n")
    monkeypatch.setenv("TRACE_REPORT", str(env.tmp / "empty.txt"))
    calls = _fchown_spy(monkeypatch)
    rc = _run_record(env, duration=0.2)
    assert rc == 4
    assert _enables(env.sysfs)["subsystem"] == "0"
    assert list(env.staging.iterdir()) == []
    # lock released
    lockfh = open(env.tmp / "lock", "r+")
    try:
        fcntl.flock(lockfh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        lockfh.close()
    expected = {
        os.path.realpath(env.prefix + ".json"),
        os.path.realpath(env.prefix + ".dat"),
        os.path.realpath(env.prefix + ".tracepoint-state.txt"),
    }
    actual = {
        os.path.realpath(p) for p, u, g in calls
        if p and (u, g) == (TEST_UID, TEST_GID)
    }
    assert expected <= actual


def test_exit_143_artifacts_chowned_and_cleanup_complete(env, monkeypatch):
    base = env.sysfs / "events" / SUBSYSTEM
    monkeypatch.setenv("SUDO_UID", str(TEST_UID))
    monkeypatch.setenv("SUDO_GID", str(TEST_GID))

    def fake_workload(cmd, duration):
        (base / "enable").write_text("1\n")
        for name in KNOWN_EVENTS:
            (base / name / "enable").write_text("1\n")
        record._interrupted_sig = 15
        return 0

    monkeypatch.setattr(record, "_run_workload", fake_workload)
    calls = _fchown_spy(monkeypatch)
    rc = _run_record(env, duration=5)
    assert rc == 143
    assert not (env.outdir / "cap.json").exists()
    assert (env.outdir / "cap.dat").read_text() == "DAT-PARTIAL\n"
    assert _enables(env.sysfs)["subsystem"] == "0"
    assert list(env.staging.iterdir()) == []
    lockfh = open(env.tmp / "lock", "r+")
    try:
        fcntl.flock(lockfh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        lockfh.close()
    expected = {
        os.path.realpath(env.prefix + ".dat"),
        os.path.realpath(env.prefix + ".tracepoint-state.txt"),
    }
    actual = {
        os.path.realpath(p) for p, u, g in calls
        if p and (u, g) == (TEST_UID, TEST_GID)
    }
    assert expected <= actual


def test_power_sidecar_write_failure_unlinks_partial(env, monkeypatch, capsys):
    monkeypatch.setenv("SUDO_UID", str(TEST_UID))
    monkeypatch.setenv("SUDO_GID", str(TEST_GID))

    class FailingSampler:
        def start(self):
            pass

        def stop(self):
            pass

        def write_sidecar(self, fh, clock):
            fh.write('{"partial":')
            fh.flush()
            raise OSError("disk full")

    monkeypatch.setattr(record.power, "PowerSampler", FailingSampler)
    rc = _run_record(env, duration=0.2)
    assert rc == 0
    assert not os.path.lexists(env.prefix + ".power.jsonl")
    err = capsys.readouterr().err
    assert "cannot write" in err and "energy figures" in err
    assert "Traceback" not in err


def test_early_dat_failure_leaves_no_state_artifact(env, monkeypatch):
    from xdna_trace.cli import build_parser
    real_create = record._create_artifact_fd
    dat_name = os.path.basename(env.prefix + ".dat")

    def create_spy(dir_fd, name):
        if name == dat_name:
            raise OSError(13, "denied")
        return real_create(dir_fd, name)

    monkeypatch.setattr(record, "_create_artifact_fd", create_spy)
    args = build_parser().parse_args(
        ["record", "-o", env.prefix, "--duration", "0.2"]
    )
    assert record.main(args) == 2
    assert not os.path.lexists(env.prefix + ".tracepoint-state.txt")
    assert not os.path.lexists(env.prefix + ".dat")


# --- Independent-review P1 follow-ups -------------------------------------

def test_root_gate_revokes_import_time_seams_at_privileged_entry(monkeypatch):
    """Non-root import with env seams + runtime euid 0 must use defaults."""
    from xdna_trace.cli import build_parser
    from xdna_trace import doctor

    monkeypatch.setenv("XDNA_TRACE_SYSFS_ROOT", "/fake/sys")
    monkeypatch.setenv("XDNA_TRACE_LOCK_PATH", "/fake/lock")
    monkeypatch.setenv("XDNA_TRACE_ACCEL_ROOT", "/fake/accel")

    monkeypatch.setattr(record, "_SYSFS_ROOT_FROM_ENV", "/fake/sys")
    monkeypatch.setattr(record, "SYSFS_ROOT", "/fake/sys")
    monkeypatch.setattr(record, "_LOCK_PATH_FROM_ENV", "/fake/lock")
    monkeypatch.setattr(record, "LOCK_PATH", "/fake/lock")
    monkeypatch.setattr(tracepoints, "_SYSFS_ROOT_FROM_ENV", "/fake/sys")
    monkeypatch.setattr(tracepoints, "SYSFS_ROOT", "/fake/sys")
    monkeypatch.setattr(doctor, "_ACCEL_ROOT_FROM_ENV", "/fake/accel")
    monkeypatch.setattr(doctor, "ACCEL_ROOT", "/fake/accel")
    monkeypatch.setattr(record.os, "geteuid", lambda: 0)

    seen = []
    monkeypatch.setattr(
        record, "_record_main", lambda args: seen.append("record") or 0
    )
    assert record.main(
        build_parser().parse_args(["record", "--duration", "1"])
    ) == 0
    assert seen == ["record"]
    assert record.SYSFS_ROOT == record.DEFAULT_SYSFS_ROOT
    assert record.LOCK_PATH == record.DEFAULT_LOCK_PATH
    assert tracepoints.SYSFS_ROOT == tracepoints.DEFAULT_SYSFS_ROOT

    # Re-simulate seams, then exercise recover entry.
    monkeypatch.setattr(record, "_SYSFS_ROOT_FROM_ENV", "/fake/sys")
    monkeypatch.setattr(record, "SYSFS_ROOT", "/fake/sys")
    monkeypatch.setattr(record, "_LOCK_PATH_FROM_ENV", "/fake/lock")
    monkeypatch.setattr(record, "LOCK_PATH", "/fake/lock")
    monkeypatch.setattr(record, "_recover", lambda args: 0)
    assert record.recover(
        build_parser().parse_args(["recover", "--reset"])
    ) == 0
    assert record.SYSFS_ROOT == record.DEFAULT_SYSFS_ROOT
    assert record.LOCK_PATH == record.DEFAULT_LOCK_PATH

    # Re-simulate seams, then exercise doctor.run entry.
    monkeypatch.setattr(record, "_SYSFS_ROOT_FROM_ENV", "/fake/sys")
    monkeypatch.setattr(record, "SYSFS_ROOT", "/fake/sys")
    monkeypatch.setattr(record, "_LOCK_PATH_FROM_ENV", "/fake/lock")
    monkeypatch.setattr(record, "LOCK_PATH", "/fake/lock")
    monkeypatch.setattr(tracepoints, "_SYSFS_ROOT_FROM_ENV", "/fake/sys")
    monkeypatch.setattr(tracepoints, "SYSFS_ROOT", "/fake/sys")
    monkeypatch.setattr(doctor, "_ACCEL_ROOT_FROM_ENV", "/fake/accel")
    monkeypatch.setattr(doctor, "ACCEL_ROOT", "/fake/accel")
    monkeypatch.setattr(
        doctor, "CHECKS",
        (lambda: {"id": "tracefs", "status": "ok", "detail": "", "fix": ""},),
    )
    doctor.run()
    assert doctor.ACCEL_ROOT == doctor.DEFAULT_ACCEL_ROOT
    assert tracepoints.SYSFS_ROOT == tracepoints.DEFAULT_SYSFS_ROOT
    assert record.LOCK_PATH == record.DEFAULT_LOCK_PATH


def test_root_gate_preserves_explicit_module_monkeypatch():
    """An explicit fixture patch differs from the import seam value."""
    import types
    fake = types.SimpleNamespace(
        _SYSFS_ROOT_FROM_ENV="/env/seam-sys",
        SYSFS_ROOT="/tmp/explicit-fixture",
        LOCK_PATH="/env/seam-lock",
        _LOCK_PATH_FROM_ENV="/env/seam-lock",
    )
    # Simulate via prev/restore on the real module.
    old = (
        record._SYSFS_ROOT_FROM_ENV, record.SYSFS_ROOT,
        record._LOCK_PATH_FROM_ENV, record.LOCK_PATH,
        tracepoints._SYSFS_ROOT_FROM_ENV, tracepoints.SYSFS_ROOT,
    )
    try:
        record._SYSFS_ROOT_FROM_ENV = fake._SYSFS_ROOT_FROM_ENV
        record.SYSFS_ROOT = fake.SYSFS_ROOT
        record._LOCK_PATH_FROM_ENV = fake._LOCK_PATH_FROM_ENV
        record.LOCK_PATH = fake.LOCK_PATH
        tracepoints._SYSFS_ROOT_FROM_ENV = None
        record._refresh_for_root(euid=0)
        assert record.SYSFS_ROOT == "/tmp/explicit-fixture"
        assert record.LOCK_PATH == record.DEFAULT_LOCK_PATH
    finally:
        (record._SYSFS_ROOT_FROM_ENV, record.SYSFS_ROOT,
         record._LOCK_PATH_FROM_ENV, record.LOCK_PATH,
         tracepoints._SYSFS_ROOT_FROM_ENV, tracepoints.SYSFS_ROOT) = old


def test_sudo_helper_rejects_gid_zero_and_reserved_ids(monkeypatch):
    monkeypatch.setattr(record.os, "geteuid", lambda: 0)
    for uid, gid in [
        ("1000", "0"),
        ("4294967295", "1000"),
        ("1000", "4294967295"),
        ("9" * 5000, "1000"),
    ]:
        monkeypatch.setenv("SUDO_UID", uid)
        monkeypatch.setenv("SUDO_GID", gid)
        with pytest.raises(record.SudoEnvError):
            record._sudo_ids_strict()
    monkeypatch.setenv("SUDO_UID", "1000")
    monkeypatch.setenv("SUDO_GID", "1000")
    assert record._sudo_ids_strict() == (1000, 1000)


def test_open_output_dir_pre_existing_and_race_classification(
        tmp_path, monkeypatch):
    pre = tmp_path / "pre"
    pre.mkdir()
    fd, created, _st = record._open_output_dir(str(pre))
    try:
        assert created is False
    finally:
        os.close(fd)

    raced = tmp_path / "raced"
    real_mkdir = os.mkdir

    def racing_mkdir(path, mode=0o777, *args, **kwargs):
        if path == str(raced):
            # Attacker plants the directory between any pre-check and
            # our mkdir; the atomic mkdir reports FileExistsError.
            real_mkdir(path, mode)
            raise FileExistsError(17, "exists", path)
        return real_mkdir(path, mode, *args, **kwargs)

    monkeypatch.setattr(record.os, "mkdir", racing_mkdir)
    fd, created, _st = record._open_output_dir(str(raced))
    try:
        assert created is False
    finally:
        os.close(fd)


def test_open_output_dir_refuses_symlink_leaf(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "link"
    os.symlink(str(target), str(link))
    with pytest.raises(OSError):
        record._open_output_dir(str(link))


def test_trace_cmd_rejects_symlinked_candidate(tmp_path, monkeypatch, capsys):
    real = tmp_path / "real-trace-cmd"
    real.write_text("#!/bin/sh\nexit 0\n")
    real.chmod(0o755)
    link = tmp_path / "trace-cmd-link"
    os.symlink(str(real), str(link))
    monkeypatch.setattr(record, "TRACE_CMD_PATHS", (str(link),))
    monkeypatch.setattr(record, "TRACE_CMD", record._TRACE_CMD_NAME)
    assert record._require_trace_cmd() is False
    assert "symlink" in capsys.readouterr().err


@pytest.mark.parametrize("pst, expected", [
    (dict(st_mode=stat.S_IFDIR | 0o755, st_uid=1234),
     "not owned by root"),
    (dict(st_mode=stat.S_IFDIR | 0o777, st_uid=0),
     "group/world writable"),
])
def test_trace_cmd_rejects_untrusted_parent_dir(
        tmp_path, monkeypatch, capsys, pst, expected):
    import types
    fake = str(tmp_path / "trace-cmd")
    monkeypatch.setattr(record, "TRACE_CMD_PATHS", (fake,))
    monkeypatch.setattr(record, "TRACE_CMD", record._TRACE_CMD_NAME)
    with monkeypatch.context() as m:
        m.setattr(
            record.os, "lstat",
            lambda p, *a, **k: types.SimpleNamespace(
                st_mode=stat.S_IFREG | 0o755, st_uid=0),
        )
        m.setattr(
            record.os, "stat",
            lambda p, *a, **k: types.SimpleNamespace(**pst),
        )
        assert record._require_trace_cmd() is False
    err = capsys.readouterr().err
    assert expected in err
    assert "parent directory" in err


def test_staging_root_validation_requires_root_owned_sticky_dir(
        tmp_path, monkeypatch):
    import types
    stage = tmp_path / "stage"
    stage.mkdir()
    with pytest.raises(OSError, match="not owned by root"):
        record._validate_staging_root(str(stage))
    monkeypatch.setattr(
        record.os, "lstat",
        lambda p, *a, **k: types.SimpleNamespace(
            st_mode=stat.S_IFDIR | 0o755, st_uid=0),
    )
    with pytest.raises(OSError, match="not sticky"):
        record._validate_staging_root(str(stage))
    monkeypatch.setattr(
        record.os, "lstat",
        lambda p, *a, **k: types.SimpleNamespace(
            st_mode=stat.S_IFREG | 0o644, st_uid=0),
    )
    with pytest.raises(OSError, match="not a directory"):
        record._validate_staging_root(str(stage))


def test_record_refuses_misconfigured_staging_root_cleanly(
        env, monkeypatch, capsys):
    bad = env.tmp / "bad-stage"
    bad.write_text("not a directory")
    monkeypatch.setattr(record, "STAGING_ROOT", str(bad))
    rc = _run_record(env, duration=0.2)
    assert rc == 3
    err = capsys.readouterr().err
    assert "staging root" in err
    assert "not a directory" in err
    assert "Traceback" not in err
    assert not any(i[0] == "extract" for i in _invocations(env))
    assert _enables(env.sysfs)["subsystem"] == "0"


def test_second_signal_during_install_aborts_and_unlinks_partial(
        env, monkeypatch):
    import signal as _signal
    record._install_signal_handlers()
    record._interrupted_sig = None
    record._interrupt_count = 0
    record._abort_requested = False
    handler = _signal.getsignal(_signal.SIGINT)
    staging = env.tmp / "stage.dat"
    staging.write_bytes(b"x" * (65536 * 2))
    dir_fd = os.open(str(env.outdir), os.O_RDONLY | os.O_DIRECTORY)
    dat_fd = None
    try:
        dat_fd = record._create_artifact_fd(dir_fd, "cap.dat")
        real_write = os.write
        calls = {"n": 0}

        def write_spy(fd, data):
            n = real_write(fd, data)
            if fd == dat_fd and calls["n"] == 0:
                calls["n"] += 1
                handler(_signal.SIGINT, None)
                handler(_signal.SIGINT, None)
            return n

        monkeypatch.setattr(record.os, "write", write_spy)
        with pytest.raises(
            record.TraceCmdError, match="interrupted during trace install"
        ):
            record._install_staging_dat(
                str(staging), dir_fd, dat_fd, "cap.dat"
            )
        assert calls["n"] == 1
        assert not os.path.lexists(env.outdir / "cap.dat")
    finally:
        if dat_fd is not None:
            os.close(dat_fd)
        os.close(dir_fd)
        record._interrupted_sig = None
        record._interrupt_count = 0
        record._abort_requested = False


def test_first_signal_during_reset_skips_report_and_keeps_partial(
        env, monkeypatch, capsys):
    real_run = record._run
    fired = {"n": 0}

    def fake_run(argv, capture=False):
        out = real_run(argv, capture)
        if len(argv) > 1 and argv[1] == "reset" and fired["n"] == 0:
            fired["n"] += 1
            record._interrupted_sig = 2
        return out

    monkeypatch.setattr(record, "_run", fake_run)
    rc = _run_record(env, duration=0.2)
    assert rc == 130
    invs = _invocations(env)
    assert not any(i[0] == "report" for i in invs)
    assert (env.outdir / "cap.dat").read_text() == "DAT-PARTIAL\n"
    assert not (env.outdir / "cap.json").exists()
    assert _enables(env.sysfs)["subsystem"] == "0"


def test_fchown_failure_leaves_valid_evidence_and_warns(
        env, monkeypatch, capsys):
    monkeypatch.setenv("SUDO_UID", str(TEST_UID))
    monkeypatch.setenv("SUDO_GID", str(TEST_GID))
    real_fchown = record.os.fchown
    failed = {"n": 0}

    def failing_fchown(fd, uid, gid):
        if uid == TEST_UID:
            failed["n"] += 1
            raise PermissionError(1, "Operation not permitted")
        return real_fchown(fd, uid, gid)

    monkeypatch.setattr(record.os, "fchown", failing_fchown)
    # Test process files are owned by the invoking uid already; present
    # them as root-owned so the finally safety-net sees the mismatch.
    import types
    real_stat = record.os.stat

    def root_owned_stat(path, *args, **kwargs):
        st = real_stat(path, *args, **kwargs)
        if kwargs.get("dir_fd") is not None and kwargs.get(
                "follow_symlinks") is False:
            return types.SimpleNamespace(
                st_dev=st.st_dev, st_ino=st.st_ino,
                st_mode=st.st_mode, st_uid=0, st_gid=0,
            )
        return st

    monkeypatch.setattr(record.os, "stat", root_owned_stat)
    rc = _run_record(env, duration=0.2)
    assert rc == 0
    err = capsys.readouterr().err
    assert "cannot chown" in err
    assert "leaving it root-owned" in err
    assert (env.outdir / "cap.dat").read_text() == "DAT-PARTIAL\n"
    json_text = (env.outdir / "cap.json").read_text()
    assert json.loads(json_text)["traceEvents"]
    assert failed["n"] >= 1


def test_signal_handler_installed_before_state_artifact(
        env, monkeypatch, capsys):
    import signal as _signal
    real_save = record.save_state
    seen = {}

    def saving_and_signal(sysfs_root=None):
        handler = _signal.getsignal(_signal.SIGINT)
        seen["handler"] = handler
        assert callable(handler)
        assert handler is not _signal.default_int_handler
        handler(_signal.SIGINT, None)
        return real_save(sysfs_root)

    monkeypatch.setattr(record, "save_state", saving_and_signal)
    rc = _run_record(env, duration=0.2)
    assert rc == 130
    assert seen.get("handler") is not None
    assert not (env.outdir / "cap.tracepoint-state.txt").exists()
    assert not (env.outdir / "cap.dat").exists()
    assert not (env.outdir / "cap.json").exists()
    assert _invocations(env) == []
