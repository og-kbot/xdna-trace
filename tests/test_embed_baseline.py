"""Offline unit tests for embed_baseline.py (WO-3).

No sysfs, no sockets, no server contact at import or test time —
CI-safe by construction (see cpu_baseline.py's lazy-import pattern).
"""
import importlib.util
import math
import pathlib

import pytest

_bench = pathlib.Path(__file__).resolve().parent.parent / "benchmarks"


def _load():
    spec = importlib.util.spec_from_file_location(
        "embed_baseline", _bench / "embed_baseline.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


eb = _load()


def test_partition_covers_all_docs_exactly_once():
    for batch in (1, 4, 8, 10, 16):
        groups = eb.partition(10, batch)
        flat = [i for g in groups for i in g]
        assert flat == list(range(10))
        assert all(len(g) <= batch for g in groups)


def test_partition_group_counts():
    assert len(eb.partition(10, 1)) == 10
    assert len(eb.partition(10, 4)) == 3
    assert len(eb.partition(10, 8)) == 2


def test_cosine_known_values():
    assert eb.cosine([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert eb.cosine([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)
    assert eb.cosine([1.0, 0.0], [-1.0, 0.0]) == pytest.approx(-1.0)
    assert eb.cosine([0.0, 0.0], [1.0, 0.0]) is None


def test_mean_cosine_scale_invariant():
    ref = [[1.0, 2.0], [3.0, 4.0]]
    same = [[10.0, 20.0], [30.0, 40.0]]
    m, _ = eb.mean_cosine(ref, same)
    assert m == pytest.approx(1.0)


def test_mean_cosine_detects_mismatch():
    # wrong-model / wrong-pooling signature: ~0.7 mean cosine must
    # fail the pre-registered 0.99 gate
    ref = [[1.0, 0.0], [0.0, 1.0]]
    other = [[0.3, 1.0], [1.0, 0.3]]
    m, _ = eb.mean_cosine(ref, other)
    assert m < 0.99


def test_load_docs_is_the_demo_corpus():
    docs = eb.load_docs()
    assert len(docs) == eb.N_DOCS
    assert all(isinstance(d, str) and d for d in docs)
