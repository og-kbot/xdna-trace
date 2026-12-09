"""Pin the timezone for the whole suite.

The lemond-journal fixtures carry naive local timestamps recorded on
the capture host (UTC+5); the journal adapter interprets naive time
via the process timezone. Without a pin, test anchors move with the
runner's TZ (CI runs UTC -> containment assertions failed on the
first pushed CI run). "XXX-5" is POSIX TZ syntax for a fixed UTC+5
zone with no DST, matching fixture provenance exactly (POSIX "XXX5" = UTC-5).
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
