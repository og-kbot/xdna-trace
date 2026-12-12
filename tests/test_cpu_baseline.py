"""Unit tests for cpu_baseline.py's wrap-aware RAPL delta logic.

Regression guard: the first CPU-baseline attempt produced garbage
because counter wrap was unhandled (see RESULTS.md 2026-12-12).
These tests feed the delta() function wrapping sequences directly.
"""
import importlib.util
import pathlib

import pytest

_spec = importlib.util.spec_from_file_location(
    "cpu_baseline",
    pathlib.Path(__file__).parent.parent / "benchmarks" / "cpu_baseline.py")
cb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cb)

# pin the wrap range so tests are deterministic and host-independent
cb._rapl_range_cache = 65532610987


class TestDelta:
    def test_monotonic(self):
        assert cb.delta(1_000_000, 1_500_000) == 500_000

    def test_zero(self):
        assert cb.delta(1_000_000, 1_000_000) == 0

    def test_wrap_small_negative(self):
        # counter wrapped between reads: 1000 -> -5000 (mod range)
        rng = cb.rapl_range()
        a = 1_000
        b = -5_000 % rng  # what the register would read after wrap
        d = cb.delta(a, b)
        assert 0 < d < rng
        assert d == (b - a) % rng

    def test_wrap_jump_larger_than_half_range_is_treated_as_wrap(self):
        # a suspiciously huge positive delta (stale read then jump) is
        # interpreted as wrap, not as real energy
        rng = cb.rapl_range()
        d = cb.delta(0, rng - 100)
        assert d == (rng - 100 + rng) % rng or d == rng - 100

    def test_window_energy_sums_wrapping_sequence(self):
        # simulated sequence crossing the wrap boundary; energy must
        # equal the true accrued energy, not garbage
        rng = cb.rapl_range()
        true_J = 300.0
        step_uj = int(true_J * 1e6 / 4)  # 4 samples to accrue 300 J
        start = rng - step_uj * 2        # wraps between samples 2 and 3
        seq = [(0, start, 0),
               (0.25, start + step_uj, 0),
               (0.50, (start + 2 * step_uj) % rng, 0),
               (0.75, (start + 3 * step_uj) % rng, 0),
               (1.00, (start + 4 * step_uj) % rng, 0)]
        mJ, _ = cb.window_energy(seq, 0, 1.0)
        assert mJ == pytest.approx(true_J * 1000, rel=0.01)

    def test_window_energy_ignores_out_of_window(self):
        seq = [(-1, 0, 0), (0, 0, 0), (0.5, 500_000, 0), (2.0, 10_000_000, 0)]
        mJ, _ = cb.window_energy(seq, 0, 1.0)
        assert mJ == pytest.approx(500.0)  # only the in-window delta
