"""Offline mock-based tests for `xdna-trace record`.

No root, no /sys, no real trace-cmd: a fake sysfs tree is injected via
the module-level record.SYSFS_ROOT and a fake `trace-cmd` stub is put
on PATH.
"""
import json
import os
import stat
import subprocess
import textwrap

import pytest

from xdna_trace import record, spans
from xdna_trace.spans import clock_from_trace
from xdna_trace.tracepoints import KNOWN_EVENTS, SUBSYSTEM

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
if [ "$1" = "report" ]; then cat "${TRACE_REPORT:-/dev/null}"; fi
if [ -n "$TRACE_FAIL_CMD" ] && [ "$1" = "$TRACE_FAIL_CMD" ]; then exit 9; fi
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
        (d / "format").write_text("format:fake\n")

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

    monkeypatch.setattr(record, "SYSFS_ROOT", str(sysfs))
    monkeypatch.setattr(record.os, "geteuid", lambda: 0)
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("TRACE_LOG", str(log))
    monkeypatch.setenv("TRACE_REPORT", str(report))

    return type("Env", (), {
        "sysfs": sysfs, "outdir": outdir, "log": log, "tmp": tmp_path,
        "prefix": str(outdir / "cap"),
    })()


def _invocations(env):
    return [l.split() for l in env.log.read_text().splitlines() if l.strip()]


def _enables(sysfs):
    base = sysfs / "events" / SUBSYSTEM
    vals = {"subsystem": (base / "enable").read_text().strip()}
    for name in KNOWN_EVENTS:
        vals[name] = (base / name / "enable").read_text().strip()
    return vals


def _run_record(env, monkeypatch=None, **kw):
    from xdna_trace.cli import build_parser
    argv = ["record", "-o", env.prefix]
    if "duration" in kw:
        argv += ["--duration", str(kw["duration"])]
    if "cmd" in kw:
        argv += ["--"] + kw["cmd"]
    args = build_parser().parse_args(argv)
    return record.main(args)


def test_invocation_sequence_start_stop_extract(env):
    """Never bare `record`; start/stop/extract/reset/report order."""
    rc = _run_record(env, duration=0)
    assert rc == 0
    invs = _invocations(env)
    flat = [" ".join(i) for i in invs]
    assert "start -e amdxdna" in flat
    assert "stop" in flat
    assert f"extract -o {env.prefix}.dat" in flat
    assert "reset" in flat
    assert f"report {env.prefix}.dat" in flat
    assert "record" not in flat
    # ordering (reset is bare: trace-cmd 3.4.0 rejects `-e` on reset)
    order = {cmd: i for i, cmd in enumerate(flat)}
    assert order["start -e amdxdna"] < order["stop"] < order[f"extract -o {env.prefix}.dat"]
    assert order[f"extract -o {env.prefix}.dat"] < order["reset"]
    assert order["reset"] < order[f"report {env.prefix}.dat"]


def test_json_export_written(env):
    rc = _run_record(env, duration=0)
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
    rc = _run_record(env, duration=0)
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
    rc = _run_record(env, duration=0)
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
    rc = _run_record(env, duration=0)
    assert rc == 0
    vals = _enables(env.sysfs)
    assert vals["subsystem"] == "1"
    assert vals["mbox_irq_handle"] == "1"
    assert vals["xdna_job"] == "0"


def test_restore_on_sigint(env, monkeypatch):
    """Simulated SIGINT mid-workload: stop runs, state restored, 130."""
    base = env.sysfs / "events" / SUBSYSTEM

    def fake_workload(cmd, duration):
        # simulate trace-cmd start having enabled everything
        (base / "enable").write_text("1\n")
        for name in KNOWN_EVENTS:
            (base / name / "enable").write_text("1\n")
        raise record.SignalExit(2)

    monkeypatch.setattr(record, "_run_workload", fake_workload)
    rc = _run_record(env, duration=5)
    assert rc == 130
    assert _enables(env.sysfs) == {"subsystem": "0", **{n: "0" for n in KNOWN_EVENTS}}
    flat = [" ".join(i) for i in _invocations(env)]
    assert "stop" in flat  # tracing was stopped before restore
    assert "extract" not in flat  # capture aborted


def test_signal_handlers_registered(env):
    record._install_signal_handlers()
    import signal as _signal
    assert _signal.getsignal(_signal.SIGINT) is not None
    handler = _signal.getsignal(_signal.SIGINT)
    with pytest.raises(record.SignalExit):
        handler(_signal.SIGINT, None)


def test_exit_3_on_trace_cmd_failure(env, monkeypatch):
    monkeypatch.setenv("TRACE_FAIL_CMD", "extract")
    rc = _run_record(env, duration=0)
    assert rc == 3


def test_exit_4_on_zero_events(env, monkeypatch):
    (env.tmp / "empty.txt").write_text("cpus=16\n")
    monkeypatch.setenv("TRACE_REPORT", str(env.tmp / "empty.txt"))
    rc = _run_record(env, duration=0)
    assert rc == 4


def test_usage_errors(env):
    assert _run_record(env) == 2  # neither duration nor cmd


def test_usage_conflict(env):
    from xdna_trace.cli import build_parser
    args = build_parser().parse_args(
        ["record", "--duration", "1", "--", "true"])
    assert record.main(args) == 2


def test_no_root_reexec_via_sudo(env, monkeypatch):
    monkeypatch.setattr(record.os, "geteuid", lambda: 1000)
    calls = []
    monkeypatch.setattr(record.os, "execvp", lambda prog, argv: calls.append((prog, argv)))
    rc = _run_record(env, duration=10)
    # stubbed execvp returns (real execvp never does); main then exits 2
    assert rc == 2
    assert calls and calls[0][0] == "sudo"
    argv = calls[0][1]
    assert argv[1:4] == [record.sys.executable, "-m", "xdna_trace.cli"]
    assert argv[4] == "record"
    assert "--duration" in argv and "10.0" in argv


def test_no_root_no_sudo(env, monkeypatch, capsys):
    monkeypatch.setattr(record.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(record.os, "execvp",
                        lambda prog, argv: (_ for _ in ()).throw(FileNotFoundError()))
    rc = _run_record(env, duration=10)
    assert rc == 2
    assert "requires root" in capsys.readouterr().err


def test_probe_drift_blocks_record(env, monkeypatch):
    # remove one event's format file -> drift
    (env.sysfs / "events" / SUBSYSTEM / "xdna_job" / "format").unlink()
    rc = _run_record(env, duration=0)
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
    assert set(clock) == {"realtime_ns", "monotonic_ns"}
    assert all(isinstance(v, int) for v in clock.values())
    # realtime_ns is epoch-scale, monotonic_ns is uptime-scale
    assert clock["realtime_ns"] > 1_600_000_000_000_000_000
    assert 0 < clock["monotonic_ns"] < clock["realtime_ns"]


def test_record_embeds_clock_metadata(env):
    rc = _run_record(env, duration=0)
    assert rc == 0
    json_path = env.prefix + ".json"
    with open(json_path) as fh:
        trace = json.load(fh)
    assert "clock" in trace
    clock = trace["clock"]
    assert set(clock) == {"realtime_ns", "monotonic_ns"}
    assert all(isinstance(v, int) for v in clock.values())
    # round-trip: metadata is usable by the join layer
    assert clock_from_trace(trace) == clock


def test_record_samples_clock_before_trace_cmd_start(env, monkeypatch):
    real_sample_clock = record.sample_clock

    def logged_sample():
        with open(env.log, "a") as fh:
            fh.write("SAMPLE_CLOCK\n")
        return real_sample_clock()

    monkeypatch.setattr(record, "sample_clock", logged_sample)
    rc = _run_record(env, duration=0)
    assert rc == 0
    lines = env.log.read_text().splitlines()
    assert lines.index("SAMPLE_CLOCK") < next(
        i for i, l in enumerate(lines) if l.startswith("start")
    )
