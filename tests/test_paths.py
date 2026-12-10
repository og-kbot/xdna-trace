"""F-06: one definition of "newest" for recover and report defaults."""
import os

from xdna_trace.paths import newest


def test_newest_prefers_mtime(tmp_path):
    a = tmp_path / "a.txt"
    b = tmp_path / "b.txt"
    a.write_text("a")
    b.write_text("b")
    os.utime(a, (1000, 1000))
    os.utime(b, (2000, 2000))
    assert newest([str(a), str(b)]) == str(b)


def test_newest_name_tiebreak(tmp_path):
    a = tmp_path / "a.txt"
    b = tmp_path / "b.txt"
    for p in (a, b):
        p.write_text("x")
        os.utime(p, (1000, 1000))
    assert newest([str(b), str(a)]) == str(b)


def test_newest_empty():
    assert newest([]) is None
