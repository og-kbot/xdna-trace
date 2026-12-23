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


def test_newest_skips_broken_symlink(tmp_path):
    good = tmp_path / "good.txt"
    good.write_text("ok")
    os.utime(good, (1000, 1000))
    broken = tmp_path / "broken.txt"
    os.symlink(str(tmp_path / "missing"), str(broken))
    assert newest([str(broken), str(good)]) == str(good)
    assert newest([str(broken)]) is None


def test_newest_skips_disappearing_and_getmtime_errors(tmp_path, monkeypatch):
    a = tmp_path / "a.txt"
    b = tmp_path / "b.txt"
    a.write_text("a")
    b.write_text("b")
    os.utime(a, (1000, 1000))
    os.utime(b, (2000, 2000))
    missing = str(tmp_path / "gone.txt")

    real_getmtime = os.path.getmtime

    def flaky_getmtime(p):
        if p == str(a):
            raise OSError("vanished")
        return real_getmtime(p)

    monkeypatch.setattr(os.path, "getmtime", flaky_getmtime)
    assert newest([str(a), missing, str(b)]) == str(b)
