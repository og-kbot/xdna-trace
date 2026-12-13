"""Unit tests for igpu_baseline.py's Vulkan pin parsing.

Offline by rule: parse_vulkaninfo is pure text parsing, record_pins
(which shells out) is exercised nowhere here.
"""
import importlib.util
import pathlib

_spec = importlib.util.spec_from_file_location(
    "igpu_baseline",
    pathlib.Path(__file__).parent.parent / "benchmarks" / "igpu_baseline.py")
ig = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ig)


class TestParseVulkaninfo:
    def test_typical_radv_summary(self):
        text = """==========
VULKAN INFO
==========

GPU0:
    deviceName        = AMD Radeon 860M Graphics (RADV KRACKAN1)
    driverName        = radv
    driverInfo        = Mesa 26.3.1-arch1.3
"""
        dev, drv = ig.parse_vulkaninfo(text)
        assert dev == "AMD Radeon 860M Graphics (RADV KRACKAN1)"
        assert drv == "radv Mesa 26.3.1-arch1.3"

    def test_missing_fields_return_none(self):
        dev, drv = ig.parse_vulkaninfo("nothing here")
        assert dev is None and drv is None


def test_import_is_offline():
    # importing the module must not have queried RAPL or vulkaninfo:
    # the shared RAPL range cache (re-exported from cpu_baseline) must
    # still be unset, i.e. no sysfs read happened at import time
    assert ig.cb._rapl_range_cache is None
    assert isinstance(ig.FLAGS, str) and "-ngl 99" in ig.FLAGS
