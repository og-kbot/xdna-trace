"""CAND-2 pure bounds-module tests (docs/DESIGN.md §CAND2, amendment v1.1).

All fixtures/expected values are synthetic and hand-checkable; the
gemma3-1b numbers in the spec are illustrative placeholders, not
anchors.  Module is stdlib-only, no I/O.
"""
import math

import pytest

from xdna_trace import bounds


def _meta(extra="", layers=None):
    if layers is None:
        layers = [
            "- {name: \"l1\", m: 1, n: 1000, k: 1000, dtype_bytes: 1, "
            "class: gemv}",
        ]
    return (
        "model: test-model\n"
        "clock_basis_hz: null\n"
        "dram_bw_gbps: null\n"
        + extra
        + "layers:\n"
        + "\n".join("  " + line for line in layers)
        + "\n"
    )


# --- metadata subset parser -----------------------------------------------

def test_parse_metadata_roundtrip_subset():
    text = (
        "# header comment\n"
        "model: test-model   # inline comment\n"
        "clock_basis_hz: 1267.0\n"
        "dram_bw_gbps: null\n"
        "model_blob_bytes: 1000000\n"
        "layers:\n"
        "  - {name: \"tok#emb\", m: 1, n: 1000, k: 1000, "
        "dtype_bytes: 1.0, class: gemv}  # a '#' inside quotes survives\n"
        "  - {name: mlp, m: 1, n: 10, k: 20, dtype_bytes: 2, class: gemm}\n"
    )
    meta = bounds.parse_metadata(text)
    assert meta["model"] == "test-model"
    assert meta["clock_basis_hz"] == 1267.0
    assert meta["dram_bw_gbps"] is None
    assert meta["model_blob_bytes"] == 1000000
    assert len(meta["layers"]) == 2
    assert meta["layers"][0] == {
        "name": "tok#emb", "m": 1, "n": 1000, "k": 1000,
        "dtype_bytes": 1.0, "class": "gemv",
    }
    assert meta["layers"][1]["name"] == "mlp"
    cfg = bounds.validate_metadata(meta)
    assert cfg["model_blob_bytes"] == 1000000
    assert cfg["layer_bytes_sum"] == 1_000_000 + 10 * 20 * 2
    assert cfg["layers"][0]["count"] == 1
    assert cfg["layers"][1]["count"] == 1


def test_parse_metadata_refuses_unsupported_syntax():
    with pytest.raises(bounds.BoundsError, match="metadata-syntax"):
        bounds.parse_metadata("model: x\nlayers:\n  - l1\n")
    with pytest.raises(bounds.BoundsError, match="metadata-syntax"):
        bounds.parse_metadata("model: x\n  nested: bad\n")
    with pytest.raises(bounds.BoundsError, match="metadata-syntax"):
        bounds.parse_metadata("model: x\nlayers: [a, b]\n")
    with pytest.raises(bounds.BoundsError, match="duplicate key"):
        bounds.parse_metadata("model: a\nmodel: b\n")


# --- sanity gates: each failure names its gate ----------------------------

def test_gate_model():
    with pytest.raises(bounds.BoundsError, match=r"\[model\]"):
        bounds.validate_metadata(
            bounds.parse_metadata(_meta().replace("model: test-model", "model: null")),
            blob_bytes=1_000_000)


def test_gate_clock_basis():
    text = _meta().replace("clock_basis_hz: null", "clock_basis_hz: -1")
    with pytest.raises(bounds.BoundsError, match=r"\[clock-basis\]"):
        bounds.validate_metadata(bounds.parse_metadata(text), blob_bytes=1_000_000)


def test_gate_dram_bw():
    text = _meta().replace("dram_bw_gbps: null", "dram_bw_gbps: 0")
    with pytest.raises(bounds.BoundsError, match=r"\[dram-bw\]"):
        bounds.validate_metadata(bounds.parse_metadata(text), blob_bytes=1_000_000)


def test_gate_no_layers():
    text = "model: m\nlayers:\n"
    with pytest.raises(bounds.BoundsError, match=r"\[no-layers\]"):
        bounds.validate_metadata(bounds.parse_metadata(text), blob_bytes=1_000_000)


def test_gate_layer_fields():
    layers = ["- {name: l1, m: 1, n: 1000, k: 1000, dtype_bytes: 1}"]
    with pytest.raises(bounds.BoundsError, match=r"\[layer-fields\]"):
        bounds.validate_metadata(
            bounds.parse_metadata(_meta(layers=layers)), blob_bytes=1_000_000)
    layers = ["- {name: l1, m: 1, n: 1000, k: 1000, dtype_bytes: 1, "
              "class: gemv, bogus: 1}"]
    with pytest.raises(bounds.BoundsError, match=r"\[layer-fields\]"):
        bounds.validate_metadata(
            bounds.parse_metadata(_meta(layers=layers)), blob_bytes=1_000_000)


def test_gate_layer_name():
    layers = ["- {name: \"\", m: 1, n: 1000, k: 1000, dtype_bytes: 1, class: gemv}"]
    with pytest.raises(bounds.BoundsError, match=r"\[layer-name\]"):
        bounds.validate_metadata(
            bounds.parse_metadata(_meta(layers=layers)), blob_bytes=1_000_000)


@pytest.mark.parametrize("dim", ["m", "n", "k"])
@pytest.mark.parametrize("bad", ["0", "-3", "1.5"])
def test_gate_layer_shape(dim, bad):
    fields = {"m": "1", "n": "1000", "k": "1000"}
    fields[dim] = bad
    layers = [
        "- {name: l1, m: %s, n: %s, k: %s, dtype_bytes: 1, class: gemv}"
        % (fields["m"], fields["n"], fields["k"])
    ]
    with pytest.raises(bounds.BoundsError, match=r"\[layer-shape\]"):
        bounds.validate_metadata(
            bounds.parse_metadata(_meta(layers=layers)), blob_bytes=1_000_000)


@pytest.mark.parametrize("bad", ["0", "-1", "null"])
def test_gate_dtype_bytes(bad):
    layers = [
        "- {name: l1, m: 1, n: 1000, k: 1000, dtype_bytes: %s, class: gemv}"
        % bad
    ]
    with pytest.raises(bounds.BoundsError, match=r"\[dtype-bytes\]"):
        bounds.validate_metadata(
            bounds.parse_metadata(_meta(layers=layers)), blob_bytes=1_000_000)


def test_gate_layer_class():
    layers = ["- {name: l1, m: 1, n: 1000, k: 1000, dtype_bytes: 1, class: conv}"]
    with pytest.raises(bounds.BoundsError, match=r"\[layer-class\]"):
        bounds.validate_metadata(
            bounds.parse_metadata(_meta(layers=layers)), blob_bytes=1_000_000)


@pytest.mark.parametrize("bad", ["0", "-2", "1.5", "null"])
def test_gate_layer_count(bad):
    layers = [
        "- {name: l1, m: 1, n: 1000, k: 1000, dtype_bytes: 1, "
        "class: gemv, count: %s}" % bad
    ]
    with pytest.raises(bounds.BoundsError, match=r"\[layer-count\]"):
        bounds.validate_metadata(
            bounds.parse_metadata(_meta(layers=layers)), blob_bytes=1_000_000)


def test_gate_blob_size_missing():
    with pytest.raises(bounds.BoundsError, match=r"\[blob-size\]"):
        bounds.validate_metadata(bounds.parse_metadata(_meta()))


@pytest.mark.parametrize("ratio", [0.49, 1.51, 2.0])
def test_gate_blob_size_ratio(ratio):
    # layer bytes = 1,000,000
    blob = int(1_000_000 / ratio)
    with pytest.raises(bounds.BoundsError, match=r"\[blob-size\]"):
        bounds.validate_metadata(
            bounds.parse_metadata(_meta()), blob_bytes=blob)


@pytest.mark.parametrize("ratio,blob", [(0.5, 2_000_000), (1.0, 1_000_000),
                                         (1.5, 1_000_000)])
def test_gate_blob_size_boundaries_accepted(ratio, blob):
    layers = None
    if ratio == 1.5:
        layers = ["- {name: l1, m: 1, n: 1500, k: 1000, "
                  "dtype_bytes: 1, class: gemv}"]
    cfg = bounds.validate_metadata(
        bounds.parse_metadata(_meta(layers=layers)), blob_bytes=blob)
    assert cfg["blob_ratio"] == pytest.approx(ratio)
    assert bounds.BLOB_SIZE_RATIO_MIN <= cfg["blob_ratio"] <= bounds.BLOB_SIZE_RATIO_MAX


def test_gate_blob_size_metadata_source():
    cfg = bounds.validate_metadata(
        bounds.parse_metadata(_meta("model_blob_bytes: 1200000\n")))
    assert cfg["model_blob_bytes"] == 1_200_000
    assert cfg["blob_source"] == "metadata model_blob_bytes"


def test_count_key_arithmetic_and_blob_gate():
    layers = [
        "- {name: l1, m: 1, n: 1000, k: 1000, dtype_bytes: 1, "
        "class: gemv, count: 2}",
    ]
    meta = bounds.parse_metadata(_meta(layers=layers, extra="model_blob_bytes: 2000000\n"))
    cfg = bounds.validate_metadata(meta)
    assert cfg["layers"][0]["count"] == 2
    # blob gate uses per-token totals: 2 * 1,000,000 bytes
    assert cfg["layer_bytes_sum"] == 2_000_000
    assert cfg["blob_ratio"] == pytest.approx(1.0)
    # blob ratio gate sees the count multiplier
    with pytest.raises(bounds.BoundsError, match=r"\[blob-size\]"):
        bounds.validate_metadata(meta, blob_bytes=1_000_000)

    plan = bounds.floor_plan(cfg["layers"], 50.0)
    assert plan[0]["dram_floor_ms"] == pytest.approx(0.02)
    out = bounds.analyze_bound(
        _meta(layers=layers, extra="model_blob_bytes: 2000000\n"),
        [0.024] * 4, blob_bytes=2_000_000,
        completion_tokens=1, device_time_ms=0.048, decode_jobs=2)
    # sum_floors = count * per-instance floor = 2 * 0.02 = 0.04 ms
    assert out["floors"]["per_token_binding_ms"] == pytest.approx(0.04)
    assert out["aggregate"]["r_agg"] == pytest.approx(0.048 / 0.04)
    assert out["verdict"]["arm"] == "H1"
    assert out["structural_gate"]["layers_per_token"] == 2
    assert out["structural_gate"]["passed"] is True
    assert out["layers"]["instances_per_token"] == 2
    assert out["tok_s"]["predicted"] == pytest.approx(25000.0)


# --- floors: hand-checkable ------------------------------------------------

def test_floors_hand_checkable():
    assert bounds.dram_floor_ms(1, 1000, 1000, 1, 50.0) == pytest.approx(0.02)
    expected_comp = 2_000_000 / (37.35 * 1e9)
    assert bounds.compute_floor_ms(1, 1000, 1000, 37.35) == \
        pytest.approx(expected_comp)
    m, n, k = 1, 262144, 1152
    b = m * n * k * 4.0
    assert bounds.dram_floor_ms(m, n, k, 4.0, 50.0) == \
        pytest.approx(b / (50.0 * 1e6))
    assert bounds.dram_floor_ms(1, 1000, 1000, 1, 50.0, 0.003) == \
        pytest.approx(0.023)
    assert bounds.compute_floor_ms(1, 1000, 1000, 37.35, 0.003) == \
        pytest.approx(expected_comp + 0.003)


def test_floor_denominators_guarded():
    with pytest.raises(bounds.BoundsError, match=r"\[dram-bw\]"):
        bounds.dram_floor_ms(1, 10, 10, 1, 0.0)
    with pytest.raises(bounds.BoundsError, match=r"\[tops\]"):
        bounds.compute_floor_ms(1, 10, 10, 0.0)


def test_tops_table_sources_and_override():
    plan = bounds.floor_plan([
        {"name": "a", "m": 1, "n": 10, "k": 10, "dtype_bytes": 0.5,
         "class": "gemv", "count": 1},
        {"name": "b", "m": 1, "n": 10, "k": 10, "dtype_bytes": 1.0,
         "class": "gemv", "count": 1},
        {"name": "c", "m": 1, "n": 10, "k": 10, "dtype_bytes": 2.0,
         "class": "gemv", "count": 1},
        {"name": "d", "m": 1, "n": 10, "k": 10, "dtype_bytes": 4.0,
         "class": "gemv", "count": 1},
        {"name": "other", "m": 1, "n": 10, "k": 10, "dtype_bytes": 1.0,
         "class": "other", "count": 1},
    ])
    assert [l["name"] for l in plan] == ["a", "b", "c", "d"]
    assert [l["tops_achievable"] for l in plan] == [37.35, 37.35, 14.52, 24.74]
    assert all("LITERATURE [2] Table 3" in l["tops_source"] for l in plan)
    plan2 = bounds.floor_plan(plan[:1], dram_bw_gbps=25.0)
    assert plan2[0]["dram_floor_ms"] == pytest.approx(
        bounds.dram_floor_ms(1, 10, 10, 0.5, 25.0))


# --- clusterer: pure function, synthetic trimodal --------------------------

def test_clusterer_trimodal_observed_shape():
    vals = (
        [0.5, 1.0, 2.0, 3.0, 4.0, 5.0]
        + [10.0, 11.0, 12.0, 13.0, 14.0, 15.0]
        + [40.0, 42.0, 44.0, 46.0, 48.0, 50.0, 52.0, 54.0, 56.0, 58.0, 60.0]
    )
    clusters = bounds.cluster_durations(vals)
    assert len(clusters) == 3
    assert [round(c["median_ms"], 3) for c in clusters] == [2.5, 12.5, 50.0]
    assert sum(c["n"] for c in clusters) == len(vals)
    assert clusters[0]["min_ms"] == 0.5 and clusters[2]["max_ms"] == 60.0


def test_clusterer_small_trimodal_with_duplicates():
    vals = [1.0, 1.0, 10.0, 10.0, 50.0, 50.0]
    clusters = bounds.cluster_durations(vals)
    assert [c["median_ms"] for c in clusters] == [1.0, 10.0, 50.0]


def test_clusterer_dense_uniform_stays_one_cluster():
    clusters = bounds.cluster_durations(list(range(1, 101)))
    assert len(clusters) == 1
    assert clusters[0]["n"] == 100
    assert clusters[0]["median_ms"] == 50.5


def test_clusterer_empty_and_singleton():
    assert bounds.cluster_durations([]) == []
    one = bounds.cluster_durations([7.5])
    assert len(one) == 1 and one[0]["median_ms"] == 7.5


def test_clusterer_knob_changes_separation():
    vals = [0.5, 1.0, 2.0, 3.0, 4.0, 5.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0]
    assert len(bounds.cluster_durations(vals)) == 2
    assert len(bounds.cluster_durations(vals, gap_fraction=0.9)) == 1


# --- matcher ---------------------------------------------------------------

def _three_layer_meta():
    layers = [
        "- {name: a, m: 1, n: 100000, k: 2000, dtype_bytes: 1, class: gemv}",
        "- {name: b, m: 1, n: 100000, k: 6000, dtype_bytes: 1, class: gemv}",
        "- {name: c, m: 1, n: 100000, k: 25000, dtype_bytes: 1, class: gemv}",
    ]
    return _meta(layers=layers)


def test_matcher_greedy_one_to_one_and_unmatched():
    edu = bounds.parse_metadata(_three_layer_meta())
    cfg = bounds.validate_metadata(edu, blob_bytes=3_300_000_000)
    plan = bounds.floor_plan(cfg["layers"], 50.0)
    extra = dict(plan[0])
    extra.update({"name": "far", "dram_floor_ms": 500.0,
                  "compute_floor_ms": 0.01, "binding_floor_ms": 500.0})

    def _band(lo, hi, n=10):
        return [lo + (hi - lo) * i / (n - 1) for i in range(n)]

    clusters = bounds.cluster_durations(
        _band(4.7, 4.9) + _band(15.4, 15.8) + _band(54.0, 56.0))
    results, unmatched = bounds.match_clusters(clusters, plan)
    assert [r["matched_layer"] for r in results] == ["a", "b", "c"]
    assert round(results[0]["r_mem"], 4) == pytest.approx(4.8 / 4.0, abs=1e-4)
    assert round(results[1]["r_mem"], 4) == pytest.approx(15.6 / 12.0, abs=1e-4)
    assert round(results[2]["r_mem"], 4) == pytest.approx(55.0 / 50.0, abs=1e-4)
    assert len({r["matched_layer"] for r in results}) == 3


def test_matcher_cluster_without_near_layer_is_unmatched():
    # amendment v1.1: no forced layer identity when the cluster is >2x
    # away from every floor
    edu = bounds.parse_metadata(_three_layer_meta())
    cfg = bounds.validate_metadata(edu, blob_bytes=3_300_000_000)
    plan = bounds.floor_plan(cfg["layers"], 50.0)
    clusters = bounds.cluster_durations([300.0 + i for i in range(10)])
    results, unmatched = bounds.match_clusters(clusters, plan)
    assert len(results) == 1
    assert results[0]["matched_layer"] is None
    assert results[0]["classification"] == "unmatched"
    assert unmatched == ["a", "b", "c"]


# --- verdict table: all four arms -----------------------------------------

def _res(arm, total_ms, r=1.2):
    return {"arm": arm, "r_binding": r, "total_ms": total_ms,
            "matched_layer": "x", "classification": "x"}


def test_verdict_constants_table_driven():
    assert bounds.H1_MEM_BAND_MAX == 1.5
    assert bounds.H2_COMPUTE_BAND_MAX == 1.5
    assert bounds.H3_FLOOR_RATIO == 2.0
    assert bounds.VERDICT_DOMINANCE_PCT == 50.0


def test_classify_cluster_arms():
    assert bounds.classify_cluster(1.3, 0.2, 10.0, 2.0)[0] == "H1"
    assert bounds.classify_cluster(0.2, 1.3, 2.0, 10.0)[0] == "H2"
    assert bounds.classify_cluster(3.0, 2.5, 10.0, 2.0)[0] == "H3"
    assert bounds.classify_cluster(1.8, 0.2, 10.0, 2.0)[0] == "unclassified"
    assert bounds.classify_cluster(3.0, 1.0, 10.0, 2.0)[0] != "H3"


def test_classify_aggregate_arms():
    assert bounds.classify_aggregate(1.2, 10.0, 2.0)[0] == "H1"
    assert bounds.classify_aggregate(1.2, 2.0, 10.0)[0] == "H2"
    assert bounds.classify_aggregate(1.2, 10.0, 10.0)[0] == "H1"
    assert bounds.classify_aggregate(2.5, 10.0, 2.0)[0] == "H3"
    assert bounds.classify_aggregate(2.5, 2.0, 10.0)[0] == "H3"
    assert bounds.classify_aggregate(1.8, 10.0, 2.0)[0] == "unclassified"
    assert bounds.classify_aggregate(0.8, 10.0, 2.0)[0] == "unclassified"
    # H1 requires DRAM >= compute; H2 requires compute >= DRAM
    assert bounds.classify_aggregate(1.2, 1.0, 2.0)[0] == "H2"


def test_verdict_arm_h1():
    v = bounds.compute_verdict([_res("H1", 80.0), _res("H1", 20.0)])
    assert v["arm"] == "H1" and v["matched_time_pct"] == 100.0
    assert v["label"] == "DRAM-bound"


def test_verdict_arm_h2():
    v = bounds.compute_verdict([_res("H2", 80.0), _res("H2", 20.0)])
    assert v["arm"] == "H2"
    assert v["label"] == "compute-bound"


def test_verdict_arm_h3():
    v = bounds.compute_verdict([_res("H3", 100.0)])
    assert v["arm"] == "H3"
    assert v["label"] == "neither floor explains"


def test_verdict_arm_mixed_partition_classified_only():
    results = [
        _res("H1", 40.0), _res("H2", 35.0), _res("H3", 35.0),
        _res("unclassified", 25.0),
    ]
    v = bounds.compute_verdict(results)
    assert v["arm"] == "mixed"
    # mixed reports only classified arms
    assert set(v["partition"]) == {"H1", "H2", "H3"}
    assert v["partition"]["H1"]["pct"] == pytest.approx(40.0 / 110.0 * 100)
    assert v["partition"]["H2"]["pct"] == pytest.approx(35.0 / 110.0 * 100)
    # unclassified time-share is reported separately, never as an arm
    assert v["unclassified"]["clusters"] == 1
    assert v["unclassified"]["pct"] == pytest.approx(25.0 / 135.0 * 100)


def test_verdict_strict_majority_threshold():
    v = bounds.compute_verdict([_res("H1", 50.0), _res("H2", 50.0)])
    assert v["arm"] == "mixed"
    v2 = bounds.compute_verdict([_res("H1", 50.1), _res("H2", 49.9)])
    assert v2["arm"] == "H1"


def test_verdict_all_unclassified_not_withheld():
    v = bounds.compute_verdict([_res("unclassified", 10.0)])
    assert v["arm"] == "unclassified"
    assert v["withheld"] is False
    assert v["partition"] == {}


# --- aggregate per-token verdict + tok/s gate ------------------------------

def test_analyze_bound_aggregate_h1_h3_unclassified():
    meta = _meta()  # 1M bytes -> 0.02 ms DRAM floor, predicted 50000 tok/s
    durations = [0.024, 0.023, 0.025, 0.024, 0.024]
    # R_agg = 0.024 / 0.02 = 1.2 -> H1
    out = bounds.analyze_bound(
        meta, durations, blob_bytes=1_000_000, completion_tokens=1,
        device_time_ms=0.024, decode_jobs=5, observed_tok_s=45_000.0)
    assert out["verdict"]["arm"] == "H1"
    assert out["verdict"]["withheld"] is False
    assert out["verdict"]["r_agg"] == pytest.approx(1.2)
    assert out["tok_s"]["within_gate"] is True
    assert out["tok_s"]["predicted"] == pytest.approx(50_000.0)
    assert out["tok_s"]["ratio"] == pytest.approx(50_000 / 45_000)

    # observed slower than floor: R_agg = 0.06/0.02 = 3 -> H3, NOT withheld
    h3 = bounds.analyze_bound(
        meta, durations, blob_bytes=1_000_000, completion_tokens=1,
        device_time_ms=0.06, decode_jobs=5, observed_tok_s=1_000.0)
    assert h3["verdict"]["arm"] == "H3"
    assert h3["verdict"]["withheld"] is False
    assert h3["tok_s"]["within_gate"] is True
    assert h3["verdict"]["r_agg"] == pytest.approx(3.0)

    # between bands -> unclassified
    un = bounds.analyze_bound(
        meta, durations, blob_bytes=1_000_000, completion_tokens=1,
        device_time_ms=0.035, decode_jobs=5, observed_tok_s=28_000.0)
    assert un["verdict"]["arm"] == "unclassified"
    assert un["verdict"]["withheld"] is False


def test_analyze_bound_aggregate_h2(monkeypatch):
    # force the compute floor to bind by making the published TOPS tiny
    monkeypatch.setitem(bounds.TOPS_BY_DTYPE_BYTES, 1.0, 1e-6)
    meta = _meta()
    out = bounds.analyze_bound(
        meta, [2400.0], blob_bytes=1_000_000, completion_tokens=1,
        device_time_ms=2400.0, decode_jobs=1)
    # compute floor = 2e6 / (1e-9 * 1e9) = 2000 ms; R_agg = 1.2 -> H2
    assert out["floors"]["per_token_compute_ms"] == pytest.approx(2000.0)
    assert out["verdict"]["arm"] == "H2"
    assert out["verdict"]["label"] == "compute-bound"


def test_analyze_bound_withheld_no_token_count():
    meta = _meta()
    out = bounds.analyze_bound(
        meta, [0.024] * 5, blob_bytes=1_000_000, observed_tok_s=45_000.0)
    assert out["verdict"]["arm"] == "withheld"
    assert out["verdict"]["withheld"] is True
    assert out["verdict"]["reason"] == bounds.NO_TOKEN_COUNT_REASON
    # bands and floors are still printed/present
    assert out["floors"]["per_token_binding_ms"] == pytest.approx(0.02)
    assert out["clusters"]["n"] == 1
    assert out["tok_s"]["within_gate"] is None
    assert bounds.NO_TOKEN_COUNT_REASON in out["tok_s"]["note"]


def test_analyze_bound_gate_direction_both_ways():
    meta = _meta()
    # observed FASTER than floor by >2x (150k vs 50k predicted) -> withhold
    fast = bounds.analyze_bound(
        meta, [0.024] * 5, blob_bytes=1_000_000, completion_tokens=1,
        device_time_ms=0.024, decode_jobs=5, observed_tok_s=150_000.0)
    assert fast["verdict"]["arm"] == "withheld"
    assert fast["verdict"]["withheld"] is True
    assert fast["verdict"]["reason"] == bounds.METADATA_SUSPECT_REASON
    assert fast["tok_s"]["within_gate"] is False
    assert fast["tok_s"]["observed_over_predicted"] > 2.0
    assert "metadata suspect — bound claims withheld" in fast["tok_s"]["note"]

    # observed SLOWER than floor (1k vs 50k predicted) -> H3 stands
    slow = bounds.analyze_bound(
        meta, [0.024] * 5, blob_bytes=1_000_000, completion_tokens=1,
        device_time_ms=0.06, decode_jobs=5, observed_tok_s=1_000.0)
    assert slow["verdict"]["arm"] == "H3"
    assert slow["verdict"]["withheld"] is False
    assert slow["tok_s"]["within_gate"] is True
    # also derive observed from device time when requests lack tok/s
    derived = bounds.analyze_bound(
        meta, [0.024] * 5, blob_bytes=1_000_000, completion_tokens=1,
        device_time_ms=0.024, decode_jobs=5)
    assert derived["verdict"]["arm"] == "H1"
    assert derived["tok_s"]["observed_source"] == "device-time derived"


def test_analyze_bound_structural_gate_both_branches():
    layers = [
        "- {name: a, m: 1, n: 100000, k: 2000, dtype_bytes: 1, class: gemv}",
        "- {name: b, m: 1, n: 100000, k: 6000, dtype_bytes: 1, class: gemv}",
        "- {name: c, m: 1, n: 100000, k: 25000, dtype_bytes: 1, class: gemv}",
    ]
    meta = _meta(layers=layers)
    durations = [4.8] * 5 + [15.6] * 5 + [55.0] * 5  # sum 377 ms

    # 15 jobs / 5 tokens = 3 jobs/token == 3 layers/token -> passes
    passed = bounds.analyze_bound(
        meta, durations, blob_bytes=3_300_000_000, completion_tokens=5,
        device_time_ms=377.0, decode_jobs=15)
    assert passed["structural_gate"]["passed"] is True
    assert passed["structural_gate"]["bundled"] is False
    assert passed["clusters"] == {"n": 3, "matched": 3, "unmatched": 0}
    assert [b["matched_layer"] for b in passed["bands"]] == ["a", "b", "c"]
    assert passed["verdict"]["arm"] == "H1"

    # 15 jobs / 100 tokens = 0.15 < 3 -> bundled, no layer identity
    bundled = bounds.analyze_bound(
        meta, durations, blob_bytes=3_300_000_000, completion_tokens=100,
        device_time_ms=377.0, decode_jobs=15)
    assert bundled["structural_gate"]["passed"] is False
    assert bundled["structural_gate"]["bundled"] is True
    assert bundled["structural_gate"]["message"] == (
        "bundled: 0.15 jobs/token < 3 layers/token — per-layer matching "
        "not applicable")
    assert bundled["clusters"]["matched"] == 0
    assert all(b["matched_layer"] is None for b in bundled["bands"])
    assert all(b["classification"] == "bundled" for b in bundled["bands"])
    assert bundled["band_verdict"] is None


def test_analyze_bound_gate_uses_count_instances():
    layers = [
        "- {name: l1, m: 1, n: 1000, k: 1000, dtype_bytes: 1, "
        "class: gemv, count: 4}",
    ]
    meta = _meta(layers=layers, extra="model_blob_bytes: 4000000\n")
    # 3 jobs/token < 4 instances/token -> bundled
    bundled = bounds.analyze_bound(
        meta, [0.024] * 3, blob_bytes=4_000_000, completion_tokens=1,
        device_time_ms=0.096, decode_jobs=3)
    assert bundled["structural_gate"]["layers_per_token"] == 4
    assert bundled["structural_gate"]["bundled"] is True
    assert "3.00 jobs/token < 4 layers/token" in \
        bundled["structural_gate"]["message"]
    # 4 jobs/token -> passes
    passed = bounds.analyze_bound(
        meta, [0.024] * 4, blob_bytes=4_000_000, completion_tokens=1,
        device_time_ms=0.096, decode_jobs=4)
    assert passed["structural_gate"]["passed"] is True
    assert passed["clusters"]["matched"] == 1


def test_analyze_bound_residual_path_capture_aware():
    meta = _meta()
    capture = {
        "sidecar_present": True,
        "clock_samples": 123,
        "mbox_events": {
            "mbox_set_tail": 599, "mbox_set_head": 601,
            "mbox_rx_worker": 601, "mbox_irq_handle": 601,
        },
        "correlated_window": True,
        "debug_points": 1799,
        "phases": False,
    }
    out = bounds.analyze_bound(
        meta, [0.06] * 5, blob_bytes=1_000_000, completion_tokens=1,
        device_time_ms=0.06, decode_jobs=5, capture=capture)
    assert out["verdict"]["arm"] == "H3"
    joined = "\n".join(out["verdict"]["residual_path"])
    assert "mbox set_tail 599" in joined and "rx_worker 601" in joined
    assert "123 NPU clock samples" in joined
    assert "1799 amdxdna_debug_point" in joined
    assert "correlated window present" in joined

    bare = bounds.analyze_bound(
        meta, [0.06] * 5, blob_bytes=1_000_000, completion_tokens=1,
        device_time_ms=0.06, decode_jobs=5, capture={})
    bare_joined = "\n".join(bare["verdict"]["residual_path"])
    assert "mbox" not in bare_joined
    assert "clock throttling" not in bare_joined
    assert "debug_point" not in bare_joined
    assert "CAND-5" in bare_joined


def test_serialization_cycle_detection():
    # repeating A/B/C 3-job pattern [F, T, T], 40 us staggered submissions
    jobs = []
    for c in range(4):
        base = c * 1.0
        jobs.append({"sent_ms": base, "end_ms": base + 0.020})
        jobs.append({"sent_ms": base + 0.040, "end_ms": base + 0.500})
        jobs.append({"sent_ms": base + 0.080, "end_ms": base + 0.600})
    res = bounds.detect_cycle_structure(jobs)
    assert res is not None
    assert res["cycle_length_jobs"] == 3
    assert res["stagger_us"] == pytest.approx(40.0, abs=1e-6)
    assert res["jobs"] == 12
    no_cycle = bounds.detect_cycle_structure(
        [{"sent_ms": i * 10.0, "end_ms": i * 10.0 + 1.0} for i in range(12)])
    assert no_cycle is None


def test_nits_fixed_overhead_and_name_list_and_clock_units():
    meta = _meta()
    with pytest.raises(bounds.BoundsError, match=r"\[fixed-overhead\]"):
        bounds.analyze_bound(
            meta, [0.024], blob_bytes=1_000_000, fixed_overhead_ms=-0.001)
    assert bounds.format_name_list(["a", "b", "c"], cap=2) == "a, b and 1 more"
    assert bounds.format_name_list(["a", "b"]) == "a, b"
    out = bounds.analyze_bound(
        meta, [0.024], blob_bytes=1_000_000, completion_tokens=1,
        device_time_ms=0.024, clock_p50_mhz=1267.0)
    assert "clocks from sidecar (p50 1267 MHz)" in "\n".join(
        out["assumptions"])
    out_hz = bounds.analyze_bound(
        meta.replace("clock_basis_hz: null", "clock_basis_hz: 1267"),
        [0.024], blob_bytes=1_000_000, completion_tokens=1,
        device_time_ms=0.024)
    assert "1267 Hz" in "\n".join(out_hz["assumptions"])


def test_analyze_bound_t_token_source_priority():
    meta = _meta()
    # all telemetry present: telemetry decode time wins over device time
    out = bounds.analyze_bound(
        meta, [0.024] * 5, blob_bytes=1_000_000, completion_tokens=2,
        device_time_ms=100.0, decode_jobs=5, telemetry_decode_ms=48.0)
    assert out["t_token_source"] == "telemetry"
    assert out["t_token_ms"] == pytest.approx(24.0)
    assert out["aggregate"]["t_token_ms"] == pytest.approx(24.0)
    assert out["aggregate"]["t_token_source"] == "telemetry"
    assert out["t_token_note"] is None
    # missing telemetry downgrades to de-queued device time + note
    down = bounds.analyze_bound(
        meta, [0.024] * 5, blob_bytes=1_000_000, completion_tokens=2,
        device_time_ms=100.0, decode_jobs=5,
        telemetry_note="telemetry incomplete — missing req-2")
    assert down["t_token_source"] == "span-dequeued"
    assert down["t_token_ms"] == pytest.approx(50.0)
    assert "req-2" in down["t_token_note"]
    assert down["aggregate"]["t_token_note"] == down["t_token_note"]
    # no correlated tokens at all -> prior span behavior label
    bare = bounds.analyze_bound(
        meta, [0.024] * 5, blob_bytes=1_000_000,
        telemetry_note="ignored without tokens")
    assert bare["t_token_source"] == "span-raw"
    assert bare["t_token_ms"] is None


def test_observed_tok_s_weighted_by_tokens():
    reqs = [
        {"completion_tokens": 100, "tok_per_s": 10.0},
        {"completion_tokens": 300, "tok_per_s": 30.0},
    ]
    assert bounds.observed_tok_s_from_requests(reqs) == pytest.approx(20.0)
    assert bounds.observed_tok_s_from_requests([]) is None


def test_analyze_bound_disclosure_completeness():
    meta = _meta()
    out = bounds.analyze_bound(
        meta, [0.024] * 5, blob_bytes=1_000_000, completion_tokens=1,
        device_time_ms=0.024, decode_jobs=5, observed_tok_s=45_000.0,
        clock_p50_mhz=1267.0, meta_file="t.meta.yaml")
    assert out["model_meta"] == meta          # verbatim provenance
    assert out["meta_file"] == "t.meta.yaml"
    c = out["constants"]
    assert c["dram_bw_gbps"] == 50.0
    assert "LITERATURE [2]" in c["dram_bw_source"]
    assert c["thresholds"]["h1_mem_band_max"] == 1.5
    assert c["thresholds"]["h3_floor_ratio"] == 2.0
    assert c["thresholds"]["tok_s_gate_factor"] == 2.0
    assert c["thresholds"]["cluster_gap_fraction"] == 0.25
    assert c["thresholds"]["match_max_ratio"] == 2.0
    assert "R_agg" in c["verdict_rule"]
    assert "1.0" in c["tops_by_dtype_used"]
    assert "LITERATURE [2] Table 3" in c["tops_by_dtype_used"]["1.0"]["source"]
    joined = "\n".join(out["assumptions"])
    assert "BW 50 GB/s" in joined
    assert "clocks from sidecar (p50 1267 MHz)" in joined
    assert "activations omitted" in joined
    assert "pre-registered" in joined
    assert "R_agg" in joined
    assert "de-queued" in joined
