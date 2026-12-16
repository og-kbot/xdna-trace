"""Pin the timezone for the whole suite.

The lemond-journal fixtures carry naive local timestamps recorded on
the capture host (UTC-5; zone provenance in
tests/fixtures/FIXTURE-NOTES.md). The journal adapter interprets
naive time via the process timezone. Without a pin, test anchors move
with the runner's TZ (CI runs UTC -> containment assertions failed on
the first pushed CI run). POSIX TZ "XXX5" is a fixed zone 5 hours
WEST of UTC (UTC-5) with no DST, matching the capture host's offset
exactly — POSIX TZ offsets run opposite to intuition.
"""
import os
import time

TZ = "XXX5"

def _pin():
    old = (os.environ.get("TZ"), time.tzname)
    os.environ["TZ"] = TZ
    time.tzset()
    return old

def _restore(old):
    if old[0] is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = old[0]
    time.tzset()

import pytest

@pytest.fixture(autouse=True)
def _fixed_timezone():
    old = _pin()
    yield
    _restore(old)


def load_report_text(text):
    """Test helper: parse trace-cmd report text (moved out of src)."""
    from xdna_trace.parse import parse_report
    return parse_report(text.splitlines())
