"""CAND-2 pure bounds-module tests (docs/CAND2-SPEC.md).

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
    # ratio 1.5: layer bytes 1.5M (n=1500) against a 1M blob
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


# --- floors: hand-checkable ------------------------------------------------

def test_floors_hand_checkable():
    # m=1, n=1000, k=1000, dtype_bytes=1 -> 1,000,000 weight bytes
    assert bounds.dram_floor_ms(1, 1000, 1000, 1, 50.0) == pytest.approx(0.02)
    # 2*m*n*k = 2,000,000 ops / (37.35e9 ops/ms)
    expected_comp = 2_000_000 / (37.35 * 1e9)
    assert bounds.compute_floor_ms(1, 1000, 1000, 37.35) == \
        pytest.approx(expected_comp)
    # dtype_bytes=4 example shape (illustrative formula check, synthetic)
    m, n, k = 1, 262144, 1152
    b = m * n * k * 4.0
    assert bounds.dram_floor_ms(m, n, k, 4.0, 50.0) == \
        pytest.approx(b / (50.0 * 1e6))
    # fixed overhead is additive and off by default
    assert bounds.dram_floor_ms(1, 1000, 1000, 1, 50.0, 0.003) == \
        pytest.approx(0.023)
    assert bounds.compute_floor_ms(1, 1000, 1000, 37.35, 0.003) == \
        pytest.approx(expected_comp + 0.003)


def test_tops_table_sources_and_override():
    plan = bounds.floor_plan([
        {"name": "a", "m": 1, "n": 10, "k": 10, "dtype_bytes": 0.5,
         "class": "gemv"},
        {"name": "b", "m": 1, "n": 10, "k": 10, "dtype_bytes": 1.0,
         "class": "gemv"},
        {"name": "c", "m": 1, "n": 10, "k": 10, "dtype_bytes": 2.0,
         "class": "gemv"},
        {"name": "d", "m": 1, "n": 10, "k": 10, "dtype_bytes": 4.0,
         "class": "gemv"},
        {"name": "other", "m": 1, "n": 10, "k": 10, "dtype_bytes": 1.0,
         "class": "other"},
    ])
    assert [l["name"] for l in plan] == ["a", "b", "c", "d"]
    assert [l["tops_achievable"] for l in plan] == [37.35, 37.35, 14.52, 24.74]
    assert all("LITERATURE [2] Table 3" in l["tops_source"] for l in plan)
    # metadata dram_bw override scales the DRAM floor
    plan2 = bounds.floor_plan(plan[:1], dram_bw_gbps=25.0)
    assert plan2[0]["dram_floor_ms"] == pytest.approx(
        bounds.dram_floor_ms(1, 10, 10, 0.5, 25.0))


# --- clusterer: pure function, synthetic trimodal --------------------------

def test_clusterer_trimodal_observed_shape():
    # synthetic bands shaped like the observed 0-5 / 10-15 / 40-60 ms
    # trimodal decode distribution (599 jobs on the real capture is not
    # required here; values are hand-checkable)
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
    # 2 samples per band, duplicates: still 3 clusters, not shattered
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
    # one knob: at 0.9 fraction the 5 ms gap is below 0.9*14.5 -> one cluster
    assert len(bounds.cluster_durations(vals, gap_fraction=0.9)) == 1


# --- matcher ---------------------------------------------------------------

def _three_layer_meta():
    # DRAM floors at BW=50: 4 ms, 12 ms, 50 ms (bytes 200M, 600M, 2.5G)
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
    # add an extra layer that no cluster is near -> unmatched layer
    extra = dict(plan[0])
    extra.update({"name": "far", "dram_floor_ms": 500.0,
                  "compute_floor_ms": 0.01, "binding_floor_ms": 500.0})
    plan.append(extra)
    def _band(lo, hi, n=10):
        return [lo + (hi - lo) * i / (n - 1) for i in range(n)]

    clusters = bounds.cluster_durations(
        _band(4.7, 4.9) + _band(15.4, 15.8) + _band(54.0, 56.0))
    results, unmatched = bounds.match_clusters(clusters, plan)
    assert [r["matched_layer"] for r in results] == ["a", "b", "c"]
    assert round(results[0]["r_mem"], 4) == pytest.approx(4.8 / 4.0, abs=1e-4)
    assert round(results[1]["r_mem"], 4) == pytest.approx(15.6 / 12.0, abs=1e-4)
    assert round(results[2]["r_mem"], 4) == pytest.approx(55.0 / 50.0, abs=1e-4)
    assert unmatched == ["far"]
    # each layer used at most once
    assert len({r["matched_layer"] for r in results}) == 3


def test_matcher_cluster_without_near_layer_is_unmatched():
    edu = bounds.parse_metadata(_three_layer_meta())
    cfg = bounds.validate_metadata(edu, blob_bytes=3_300_000_000)
    plan = bounds.floor_plan(cfg["layers"], 50.0)
    clusters = bounds.cluster_durations([300.0 + i for i in range(10)])
    results, unmatched = bounds.match_clusters(clusters, plan)
    assert len(results) == 1
    assert results[0]["matched_layer"] is not None
    assert len(unmatched) == 2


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
    # H3 requires >2 vs BOTH floors (HR1: 3.0 but R_comp 1.0 fails)
    assert bounds.classify_cluster(3.0, 1.0, 10.0, 2.0)[0] != "H3"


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


def test_verdict_arm_mixed_partition():
    results = [_res("H1", 40.0), _res("H2", 35.0), _res("H3", 25.0)]
    v = bounds.compute_verdict(results)
    assert v["arm"] == "mixed"
    assert v["partition"]["H1"]["pct"] == pytest.approx(40.0)
    assert v["partition"]["H2"]["pct"] == pytest.approx(35.0)
    assert v["partition"]["H3"]["pct"] == pytest.approx(25.0)


def test_verdict_strict_majority_threshold():
    # 50/50 is not >50%, so it is mixed, not collapsed
    v = bounds.compute_verdict([_res("H1", 50.0), _res("H2", 50.0)])
    assert v["arm"] == "mixed"
    # strict majority -> dominant arm
    v2 = bounds.compute_verdict([_res("H1", 50.1), _res("H2", 49.9)])
    assert v2["arm"] == "H1"


# --- tok/s cross-anchor + withheld verdict --------------------------------

def test_analyze_bound_tok_s_gate_withholds_verdict():
    meta = _meta()  # one layer: 1M bytes -> 0.02 ms DRAM floor, pred 50000 tok/s
    durations = [0.024, 0.023, 0.025, 0.024, 0.024]  # R ~1.2 -> H1
    ok = bounds.analyze_bound(meta, durations, blob_bytes=1_000_000,
                              observed_tok_s=45_000.0)
    assert ok["verdict"]["arm"] == "H1"
    assert ok["tok_s"]["within_gate"] is True
    assert ok["tok_s"]["predicted"] == pytest.approx(50_000.0)
    assert ok["tok_s"]["ratio"] == pytest.approx(50_000 / 45_000)

    bad = bounds.analyze_bound(meta, durations, blob_bytes=1_000_000,
                               observed_tok_s=10_000.0)  # ratio 5x
    assert bad["verdict"]["arm"] == "withheld"
    assert bad["verdict"]["withheld"] is True
    assert bad["verdict"]["reason"] == (
        "metadata suspect — bound claims withheld")
    assert bad["tok_s"]["within_gate"] is False
    assert "metadata suspect — bound claims withheld" in bad["tok_s"]["note"]


def test_analyze_bound_without_observed_tok_s_does_not_withhold():
    meta = _meta()
    out = bounds.analyze_bound(meta, [0.024] * 5, blob_bytes=1_000_000)
    assert out["verdict"]["arm"] == "H1"
    assert out["tok_s"]["observed"] is None
    assert out["tok_s"]["within_gate"] is None
    assert "unavailable" in out["tok_s"]["note"]


def test_observed_tok_s_weighted_by_tokens():
    reqs = [
        {"completion_tokens": 100, "tok_per_s": 10.0},
        {"completion_tokens": 300, "tok_per_s": 30.0},
    ]
    # total tokens 400, total token-time 10s + 10s = 20s -> 20 tok/s
    assert bounds.observed_tok_s_from_requests(reqs) == pytest.approx(20.0)
    assert bounds.observed_tok_s_from_requests([]) is None


def test_analyze_bound_disclosure_completeness():
    meta = _meta()
    out = bounds.analyze_bound(
        meta, [0.024] * 5, blob_bytes=1_000_000,
        observed_tok_s=45_000.0, clock_p50_mhz=1267.0, meta_file="t.meta.yaml")
    assert out["model_meta"] == meta          # verbatim provenance
    assert out["meta_file"] == "t.meta.yaml"
    c = out["constants"]
    assert c["dram_bw_gbps"] == 50.0
    assert "LITERATURE [2]" in c["dram_bw_source"]
    assert c["thresholds"]["h1_mem_band_max"] == 1.5
    assert c["thresholds"]["h3_floor_ratio"] == 2.0
    assert c["thresholds"]["tok_s_gate_factor"] == 2.0
    assert c["thresholds"]["cluster_gap_fraction"] == 0.25
    assert "1.0" in c["tops_by_dtype_used"]
    assert "LITERATURE [2] Table 3" in c["tops_by_dtype_used"]["1.0"]["source"]
    joined = "\n".join(out["assumptions"])
    assert "BW 50 GB/s" in joined
    assert "clocks from sidecar (p50 1267 MHz)" in joined
    assert "activations omitted" in joined
    assert "pre-registered" in joined
    assert "1.5/2" in joined or "1.5" in joined
