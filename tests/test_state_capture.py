"""Unit tests for the harness-native per-trial state capture
(WO-2, Part A): read_mhz / find_k10temp / capture_state in
cpu_baseline.py.

All tests run against fixture-sampled /proc and /sys content under
tests/fixtures/state/ — no real sysfs reads at import or test time
(the module attrs are redirected, same pattern as _rapl_range_cache).
Missing k10temp degrades to a None field, not a failure.
"""
import importlib.util
import pathlib

import pytest

_spec = importlib.util.spec_from_file_location(
    "cpu_baseline",
    pathlib.Path(__file__).parent.parent / "benchmarks" / "cpu_baseline.py")
cb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cb)

FIX = pathlib.Path(__file__).parent / "fixtures" / "state"


@pytest.fixture(autouse=True)
def fixture_paths(monkeypatch):
    """Point every state-capture source at fixture content (or at a
    nonexistent path, for the degrade cases)."""
    monkeypatch.setattr(cb, "CPUINFO_PATH", FIX / "cpuinfo.txt")
    monkeypatch.setattr(cb, "HWMON_ROOT", FIX / "hwmon")
    monkeypatch.setattr(cb, "GOVERNOR_PATH",
                        FIX / "no-such-governor")   # absent -> None
    yield


class TestReadMhz:
    def test_parses_fixture(self):
        assert cb.read_mhz() == [3537.186, 2458.398, 3525.200]

    def test_missing_cpuinfo_degrades(self):
        assert cb.read_mhz(FIX / "no-such-file") is None

    def test_garbage_lines_skipped(self, tmp_path):
        p = tmp_path / "cpuinfo"
        p.write_text("cpu MHz\t\t: not-a-number\ncpu MHz\t\t: 1000.5\n")
        assert cb.read_mhz(p) == [1000.5]


class TestFindK10temp:
    def test_selects_by_name_not_index(self):
        # fixture has hwmon4=nvme and hwmon5=k10temp; must pick hwmon5
        assert cb.find_k10temp() == FIX / "hwmon" / "hwmon5" / "temp1_input"

    def test_missing_hwmon_root(self):
        assert cb.find_k10temp(FIX / "no-such-dir") is None

    def test_no_k10temp_among_hwmons(self, tmp_path):
        (tmp_path / "hwmon0").mkdir()
        (tmp_path / "hwmon0" / "name").write_text("nvme\n")
        assert cb.find_k10temp(tmp_path) is None


class TestCaptureState:
    def test_full_snapshot(self):
        st = cb.capture_state()
        assert st["cpu_mhz"] == [3537.186, 2458.398, 3525.200]
        assert st["tctl_c"] == pytest.approx(49.85)
        assert st["governor"] is None   # absent fixture -> None, not crash

    def test_missing_k10temp_tctl_is_none(self, monkeypatch):
        monkeypatch.setattr(cb, "HWMON_ROOT", FIX / "no-such-dir")
        st = cb.capture_state()
        assert st["tctl_c"] is None
        assert st["cpu_mhz"]            # MHz still captured

    def test_garbage_temp_degrades_to_none(self, monkeypatch, tmp_path):
        hw = tmp_path / "hwmon9"
        hw.mkdir()
        (hw / "name").write_text("k10temp\n")
        (hw / "temp1_input").write_text("garbage\n")
        monkeypatch.setattr(cb, "HWMON_ROOT", tmp_path)
        assert cb.capture_state()["tctl_c"] is None
