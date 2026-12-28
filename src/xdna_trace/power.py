"""Power/clock sampler (v0.6.0).

A thread inside `record` that samples QUERY_SENSORS + QUERY_CLOCK_
METADATA every 250 ms (measured ioctl cost p50 1.17 ms — 0.5% duty),
keeping samples in memory; the sidecar (PREFIX.power.jsonl) is
written at capture end, when the FINAL clock dict exists (drift
calibration happens after extraction — the header cannot be written
at start). A SIGKILL loses the sidecar and the trace JSON together;
that is deliberate — the artifacts live and die together.

Clock discipline (D1): each sample records t_pre/t_post monotonic ns
bracketing the ioctl; the sample timestamp is the midpoint, and
ts_trace_us converts to the trace's axis via the clock dict's
drift_ns (ft_ts = real_mono - drift). No interpolation, no smoothing
— consumers see the grid we actually sampled.

This module is enrichment, not identity: absence of the sidecar is a
warn in report/correlate, never a refusal.
"""
import os
import threading
import time

from . import doctor, jsonio
from .spans import is_finite_number, nearest_rank, validate_clock_fields

POWER_SUFFIX = ".power.jsonl"
SIDECAR_VERSION = 1
INTERVAL_S = 0.25

# Sidecar input bounds (documented in SECURITY.md); also re-exported
# at module level so callers/tests can inspect or monkeypatch them.
MAX_SIDECAR_BYTES = jsonio.MAX_SIDECAR_BYTES
MAX_SIDECAR_LINE_CHARS = jsonio.MAX_SIDECAR_LINE_CHARS


def to_trace_us(mono_ns, clock):
    """Real CLOCK_MONOTONIC ns -> the trace's timestamp axis (µs).

    Trace axis = ftrace clock ts; parse's calibration establishes
    ft_ts = real_mono - drift_ns (spans.py treats trace ts*1000 as
    monotonic ns post-correction). Without calibration data
    (offset_source clock_sample), drift is assumed 0 and the consumer
    is warned by report/correlate.
    """
    if not is_finite_number(mono_ns):
        raise ValueError(
            f"monotonic timestamp must be a finite number, got {mono_ns!r}"
        )
    drift = 0
    if isinstance(clock, dict):
        if "drift_ns" in clock:
            drift = clock["drift_ns"]
            if not is_finite_number(drift):
                raise ValueError(
                    "clock drift_ns must be a finite number, "
                    f"got {drift!r}"
                )
    return (mono_ns - drift) / 1000.0


class PowerSampler:
    """In-memory sampler; write_sidecar() at capture end."""

    def __init__(self, probe=None, interval=INTERVAL_S):
        self._probe = probe or self._default_probe
        self._interval = interval
        self._stop = threading.Event()
        self._thread = None
        self.samples = []  # dicts; also error entries
        self._errors = 0

    @staticmethod
    def _default_probe():
        dev = doctor._find_accel_dev()
        if dev is None:
            raise OSError("no accel device")
        return doctor._sensor_probe(dev)

    def start(self):
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self):
        while not self._stop.is_set():
            t_pre = time.monotonic_ns()
            try:
                sensors, clocks = self._probe()
            except (OSError, ValueError, IndexError) as exc:
                self._errors += 1
                if self._errors <= 3 or self._errors % 20 == 0:
                    self.samples.append({
                        "v": SIDECAR_VERSION, "error": str(exc),
                        "t_mono_ns": t_pre,
                    })
            else:
                t_post = time.monotonic_ns()
                power = next((s["input"] for s in sensors.values()
                              if s["type"] == doctor.SENSOR_TYPE_POWER), None)
                self.samples.append({
                    "v": SIDECAR_VERSION,
                    "t_mono_ns": (t_pre + t_post) // 2,
                    "power_mw": power,
                    # "MP_NPU_CLOCK 1147 MHz" -> 1147
                    "npu_clk_mhz": (int(clocks[0].split()[-2])
                                    if clocks else None),
                    "h_clk_mhz": (int(clocks[1].split()[-2])
                                  if len(clocks) > 1 else None),
                })
            self._stop.wait(self._interval)

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2 * self._interval + 1)

    def write_sidecar(self, fh, clock):
        """Write the sidecar body to an already-opened file object.

        record opens PREFIX.power.jsonl through the output directory
        fd (root must not follow a symlink planted by the dropped
        workload mid-run).
        Header carries the FINAL clock dict (drift included).
        Returns (n_ok, n_err).
        """
        fh.write(jsonio.dumps_strict({
            "v": SIDECAR_VERSION,
            "clock": clock,          # verbatim — F-01 lesson
            "interval_ms": int(self._interval * 1000),
            "kernel": os.uname().release,
        }) + "\n")
        for s in self.samples:
            line = dict(s)
            if "t_mono_ns" in line and "error" not in line:
                line["ts_trace_us"] = to_trace_us(
                    line["t_mono_ns"], clock)
            fh.write(jsonio.dumps_strict(
                line, separators=(",", ":")
            ) + "\n")
        ok = sum(1 for s in self.samples if "error" not in s)
        return (ok, len(self.samples) - ok)



# --- consumers (D3: derived, labeled derived, never fabricated) --------------


def find_sidecar(trace_path):
    """PREFIX.power.jsonl next to PREFIX.json, or None."""
    if not trace_path.endswith(".json"):
        return None
    cand = trace_path[:-len(".json")] + POWER_SUFFIX
    return cand if os.path.isfile(cand) else None


def load_sidecar(path):
    """Returns (header, [(ts_trace_us, mw), ...], [(ts, mhz), ...]).

    The third element carries the NPU clock samples — the frame's
    clock disclosure (DESIGN.md §FRAME). Raises ValueError on
    schema mismatch or hostile/malformed input (bounded size/line
    length, strict JSON, finite numeric fields); absence is the
    caller's concern (warn, not fail)."""
    header = None
    samples = []
    clks = []
    text = jsonio.read_text_bounded(
        path, MAX_SIDECAR_BYTES,
        max_line_chars=MAX_SIDECAR_LINE_CHARS,
        desc="power sidecar",
    )
    for i, line in enumerate(text.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            obj = jsonio.loads_strict(line)
        except (ValueError, OverflowError, RecursionError) as exc:
            raise ValueError(
                f"{path}: bad JSON line {i + 1}: {exc}"
            ) from exc
        if not isinstance(obj, dict):
            raise ValueError(
                f"{path}: sidecar line {i + 1} is not a JSON object"
            )
        if i == 0 and "clock" in obj:
            validate_clock_fields(obj["clock"], require_core=False)
            header = obj
            continue
        if obj.get("v") != SIDECAR_VERSION:
            raise ValueError(
                f"{path}: sidecar version {obj.get('v')!r} "
                f"!= {SIDECAR_VERSION}"
            )
        if "error" in obj or "power_mw" not in obj:
            continue
        # hosts without a power sensor emit null samples; skipping
        # them is honest (the gap is real), crashing is not
        if obj.get("power_mw") is None:
            continue
        if "ts_trace_us" not in obj:
            continue
        ts = obj["ts_trace_us"]
        mw = obj["power_mw"]
        if not is_finite_number(ts):
            raise ValueError(
                f"{path}: line {i + 1}: invalid ts_trace_us {ts!r}"
            )
        if not is_finite_number(mw):
            raise ValueError(
                f"{path}: line {i + 1}: invalid power_mw {mw!r}"
            )
        clk = obj.get("npu_clk_mhz")
        if clk is not None:
            if not is_finite_number(clk):
                raise ValueError(
                    f"{path}: line {i + 1}: invalid npu_clk_mhz {clk!r}"
                )
            clks.append((ts, clk))
        samples.append((ts, mw))
    if header is None:
        raise ValueError(f"{path}: no versioned header line")
    samples.sort()
    clks.sort()
    return header, samples, clks


def clock_stats(clks):
    """Frame clock disclosure (DESIGN.md §FRAME): p10/p50/p90 nearest-rank
    over the sidecar's NPU clock samples. Returns None when there are
    no samples — the caller discloses the absence, never invents a
    figure. The sample grid is what we measured (D1: no smoothing,
    no interpolation)."""
    if not clks:
        return None
    mhz = sorted(c[1] for c in clks)
    return {
        "p10": nearest_rank(mhz, 10),
        "p50": nearest_rank(mhz, 50),
        "p90": nearest_rank(mhz, 90),
        "n": len(mhz),
    }


def energy_mj(samples, start_us, end_us):
    """Trapezoid ∫power over [start_us, end_us] from the sample grid.

    Returns None when fewer than 2 samples fall in the window —
    integrating over a sparse grid is fabrication-adjacent, so the
    figure is omitted rather than invented. Units: mW * µs = nJ;
    /1e6 -> mJ.
    """
    pts = [(ts, mw) for ts, mw in samples if start_us <= ts <= end_us]
    if len(pts) < 2:
        return None
    # B-10: clamp the window edges to interpolated boundary power so a
    # request not aligned to the sample grid does not silently lose up
    # to one interval per edge (up to 20% of a 2.5 s request).
    before = [s for s in samples if s[0] < start_us]
    after = [s for s in samples if s[0] > end_us]
    if before and (not pts or pts[0][0] > start_us):
        t0, p0 = before[-1]
        t1, p1 = pts[0] if pts else (end_us, before[-1][1])
        if t1 > t0:
            frac = (start_us - t0) / (t1 - t0)
            pts.insert(0, (start_us, p0 + (p1 - p0) * frac))
    if after and (not pts or pts[-1][0] < end_us):
        t0, p0 = pts[-1] if pts else (start_us, after[0][1])
        t1, p1 = after[0]
        if t1 > t0:
            frac = (end_us - t0) / (t1 - t0)
            pts.append((end_us, p0 + (p1 - p0) * frac))
    area = 0.0
    for (t0, p0), (t1, p1) in zip(pts, pts[1:]):
        area += (p0 + p1) / 2.0 * (t1 - t0)
    return area / 1e6  # nJ -> mJ
