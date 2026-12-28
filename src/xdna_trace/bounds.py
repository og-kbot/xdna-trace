"""Metadata-driven bound classification (docs/DESIGN.md §CAND2).

Pure module: stdlib only, no I/O.  The report reads the operator's
metadata file and supplies its verbatim text plus the observed device
brackets; everything here is deterministic arithmetic and validation.

Constants are defined once and carried into both the text and JSON
renderings (report.py formats from the dict this module returns), so a
threshold or source note cannot drift between the two outputs.
"""
import math
import re
import statistics

# --- fixed model/physics constants -----------------------------------------

# LITERATURE [2] §5.2.1: effective DRAM bandwidth available to the NPU
# measured ~50 GB/s on XDNA2 (Ryzen AI 7 350 / Krackan Point), vs ~15 GB/s
# on XDNA1.  Overridable in metadata via dram_bw_gbps.
DEFAULT_DRAM_BW_GBPS = 50.0
DRAM_BW_SOURCE = (
    "LITERATURE [2] §5.2.1 effective DRAM BW ~50 GB/s (XDNA2, Ryzen AI 7 350)"
)

# Achievable array TOPS from LITERATURE [2] Tables 2–3 (XDNA2, Ryzen AI 7
# 350, whole-array balanced kernels, ~4K GEMM, column-major B; ACTUAL
# measured values, with peak in parentheses):
#   int8-int8   37.35 actual (39.52 peak), GEMM 4032x4320x4608
#   int8-int16  30.77 actual (35.39 peak), GEMM 4096x4320x4480
#   int8-int32  24.74 actual (29.49 peak), GEMM ~4K
#   bf16        14.52 actual (15.81 peak), GEMM 4032x4224x4608
# dtype_bytes selects the closest published row: 1 B -> int8-int8,
# 2 B -> bf16, 4 B -> int8-int32 (no fp32 row in [2]; disclosed), and
# sub-byte (0.5 B, int4-like) has no row so it is bounded by the best
# measured array (int8-int8 37.35 TOPS — an optimistic compute floor).
TOPS_BY_DTYPE_BYTES = {
    0.5: 37.35,
    1.0: 37.35,
    2.0: 14.52,
    4.0: 24.74,
}
TOPS_SOURCES_BY_DTYPE_BYTES = {
    0.5: ("LITERATURE [2] Table 3: no sub-byte row; bounded by best measured "
          "array int8-int8 37.35 TOPS actual (peak 39.52)"),
    1.0: ("LITERATURE [2] Table 3: int8-int8 37.35 TOPS actual (peak 39.52), "
          "~4K GEMM 4032x4320x4608 col-major B"),
    2.0: ("LITERATURE [2] Table 3: bf16 14.52 TOPS actual (peak 15.81), "
          "~4K GEMM 4032x4224x4608 col-major B"),
    4.0: ("LITERATURE [2] Table 3: int8-int32 24.74 TOPS actual (peak 29.49), "
          "~4K GEMM; no fp32 row — disclosed approximation for 4-byte widths"),
}
TOPS_FALLBACK_SOURCE = (
    "LITERATURE [2] Table 3: no row for this width; bounded by best "
    "measured array int8-int8 37.35 TOPS actual (disclosed fallback)"
)

# --- analysis knobs (one constant each, greppable) -------------------------

BLOB_SIZE_RATIO_MIN = 0.5
BLOB_SIZE_RATIO_MAX = 1.5
CLUSTER_GAP_FRACTION = 0.25          # gap >= 25% of running cluster range
H1_MEM_BAND_MAX = 1.5                # H1: R_agg in [1.0, 1.5], DRAM >= compute
H2_COMPUTE_BAND_MAX = 1.5            # H2: R_agg in [1.0, 1.5], compute >= DRAM
H3_FLOOR_RATIO = 2.0                 # H3: R_agg > 2.0
VERDICT_DOMINANCE_PCT = 50.0         # per-band partition majority (>50%)
TOK_S_GATE_FACTOR = 2.0              # observed >2x floor tok/s withholds
MATCH_MAX_RATIO = 2.0                # cluster/layer match only within 2x
MATCH_MAX_LOG_R = math.log(MATCH_MAX_RATIO)
CYCLE_DETECT_MIN_FRACTION = 0.8      # serialization pattern match threshold
CYCLE_DETECT_MAX_K = 8
UNMATCHED_LAYER_DISPLAY_CAP = 8

# Named verdict reasons (amendment v1.1)
NO_TOKEN_COUNT_REASON = "no token count (pass --correlated with SSE)"
NO_DEVICE_TIME_REASON = "no correlated request device time"
METADATA_SUSPECT_REASON = "metadata suspect — bound claims withheld"

ALLOWED_CLASSES = ("gemv", "gemm", "other")
MODELED_CLASSES = ("gemv", "gemm")
_ALLOWED_TOP_KEYS = {
    "model", "clock_basis_hz", "dram_bw_gbps", "model_blob_bytes", "layers",
}
_LAYER_KEYS = {"name", "m", "n", "k", "dtype_bytes", "class", "count"}
_REQUIRED_LAYER_KEYS = {"name", "m", "n", "k", "dtype_bytes", "class"}

DRAM_FLOOR_FORMULA = "ms = m*n*k*dtype_bytes / (BW_gbps * 1e6)"
COMPUTE_FLOOR_FORMULA = "ms = 2*m*n*k / (TOPS_achievable * 1e9)"


class BoundsError(ValueError):
    """Malformed metadata or a failed sanity gate (named in the message)."""


# --- YAML subset parser ----------------------------------------------------

def _strip_comment(line):
    out = []
    quote = None
    escape = False
    for ch in line:
        if escape:
            out.append(ch)
            escape = False
            continue
        if quote:
            out.append(ch)
            if ch == "\\" and quote == '"':
                escape = True
            elif ch == quote:
                quote = None
        else:
            if ch in ('"', "'"):
                quote = ch
                out.append(ch)
            elif ch == "#":
                break
            else:
                out.append(ch)
    return "".join(out).rstrip()


def _split_commas(text):
    parts = []
    cur = []
    quote = None
    escape = False
    depth = 0
    for ch in text:
        if escape:
            cur.append(ch)
            escape = False
            continue
        if quote:
            cur.append(ch)
            if ch == "\\" and quote == '"':
                escape = True
            elif ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
            cur.append(ch)
        elif ch in "[{":
            depth += 1
            cur.append(ch)
        elif ch in "]}":
            depth -= 1
            cur.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if quote is not None or depth != 0:
        raise BoundsError("metadata-syntax: unbalanced quotes or brackets")
    parts.append("".join(cur))
    return parts


def _parse_scalar(text, lineno):
    s = text.strip()
    if not s:
        raise BoundsError(f"metadata-syntax: line {lineno}: empty value")
    if s[0] in ('"', "'"):
        if len(s) < 2 or s[-1] != s[0]:
            raise BoundsError(
                f"metadata-syntax: line {lineno}: unterminated quoted string")
        if s[0] == '"':
            import json
            try:
                return json.loads(s)
            except ValueError as exc:
                raise BoundsError(
                    f"metadata-syntax: line {lineno}: bad double-quoted "
                    f"string: {exc}") from None
        return s[1:-1]
    if s in ("null", "Null", "NULL", "~"):
        return None
    if re.fullmatch(r"[+-]?\d+", s):
        return int(s)
    if re.fullmatch(
            r"[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?", s):
        try:
            v = float(s)
        except ValueError:
            raise BoundsError(
                f"metadata-syntax: line {lineno}: bad number {s!r}") from None
        if not math.isfinite(v):
            raise BoundsError(
                f"metadata-syntax: line {lineno}: non-finite number {s!r}")
        return v
    return s


def _parse_flow_mapping(text, lineno):
    inner = text.strip()
    if not (inner.startswith("{") and inner.endswith("}")):
        raise BoundsError(
            f"metadata-syntax: line {lineno}: layer entry must be a flow "
            "mapping '{key: value, ...}'"
        )
    inner = inner[1:-1].strip()
    if not inner:
        raise BoundsError(
            f"metadata-syntax: line {lineno}: empty layer mapping")
    result = {}
    for raw_item in _split_commas(inner):
        item = raw_item.strip()
        if not item:
            raise BoundsError(
                f"metadata-syntax: line {lineno}: empty item in flow mapping")
        # split on the first colon outside quotes
        quote = None
        colon = -1
        for i, ch in enumerate(item):
            if quote:
                if ch == quote:
                    quote = None
            elif ch in ('"', "'"):
                quote = ch
            elif ch == ":":
                colon = i
                break
        if colon < 1:
            raise BoundsError(
                f"metadata-syntax: line {lineno}: expected 'key: value' in "
                f"layer item {item!r}"
            )
        key = item[:colon].strip()
        if key and key[0] in ('"', "'") and key[-1] == key[0]:
            key = _parse_scalar(key, lineno)
        if not isinstance(key, str) or not re.fullmatch(
                r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise BoundsError(
                f"metadata-syntax: line {lineno}: bad layer key {key!r}")
        if key in result:
            raise BoundsError(
                f"metadata-syntax: line {lineno}: duplicate layer key "
                f"{key!r}")
        result[key] = _parse_scalar(item[colon + 1:], lineno)
    return result


def parse_metadata(text):
    """Parse the supported metadata YAML subset into a dict.

    Supported shape: top-level `key: value` scalar lines plus a `layers:`
    block of `- {k: v, ...}` flow-mapping items.  Anything else is refused
    with a one-line actionable BoundsError.
    """
    if not isinstance(text, str):
        raise BoundsError("metadata-syntax: metadata must be text")
    meta = {
        "model": None,
        "clock_basis_hz": None,
        "dram_bw_gbps": None,
        "model_blob_bytes": None,
        "layers": [],
    }
    seen = set()
    in_layers = False
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = _strip_comment(raw).strip()
        if not line:
            continue
        if in_layers and line.startswith("-"):
            rest = line[1:].strip()
            meta["layers"].append(_parse_flow_mapping(rest, lineno))
            continue
        in_layers = False
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$", line)
        if not m:
            raise BoundsError(
                f"metadata-syntax: line {lineno}: expected 'key: value' or "
                "'- {k: v, ...}'"
            )
        key, val_s = m.group(1), m.group(2).strip()
        if key in seen:
            raise BoundsError(
                f"metadata-syntax: line {lineno}: duplicate key {key!r}")
        seen.add(key)
        if key == "layers":
            if val_s:
                raise BoundsError(
                    f"metadata-syntax: line {lineno}: 'layers:' must be "
                    "followed by '- {k: v, ...}' entries on indented lines"
                )
            in_layers = True
            continue
        if key not in _ALLOWED_TOP_KEYS:
            raise BoundsError(
                f"metadata-syntax: line {lineno}: unsupported key {key!r} "
                "(allowed: model, clock_basis_hz, dram_bw_gbps, "
                "model_blob_bytes, layers)"
            )
        meta[key] = _parse_scalar(val_s, lineno)
    return meta


# --- sanity gates ----------------------------------------------------------

def _is_number(v):
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(v))


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def validate_metadata(meta, blob_bytes=None):
    """Apply the CAND-2 hard sanity gates, naming the failing gate.

    Returns a normalized config dict.  `blob_bytes` is the CLI override
    (--model-blob-bytes); otherwise metadata's model_blob_bytes is used.
    """
    model = meta.get("model")
    if not isinstance(model, str) or not model.strip():
        raise BoundsError(
            "bounds gate failed [model]: metadata must declare a non-empty "
            "'model' string")

    clock = meta.get("clock_basis_hz")
    if clock is not None:
        if not _is_number(clock) or clock <= 0:
            raise BoundsError(
                "bounds gate failed [clock-basis]: clock_basis_hz must be "
                f"null or a positive finite number, got {clock!r}")

    dram_bw = meta.get("dram_bw_gbps")
    if dram_bw is not None:
        if not _is_number(dram_bw) or dram_bw <= 0:
            raise BoundsError(
                "bounds gate failed [dram-bw]: dram_bw_gbps must be null or "
                f"a positive finite number, got {dram_bw!r}")

    layers_in = meta.get("layers")
    if not isinstance(layers_in, list) or not layers_in:
        raise BoundsError(
            "bounds gate failed [no-layers]: metadata must define at least "
            "one layer under 'layers:'")

    layers = []
    for idx, raw in enumerate(layers_in):
        if not isinstance(raw, dict):
            raise BoundsError(
                f"bounds gate failed [layer-fields]: layer #{idx + 1} must "
                "be a mapping")
        unknown = set(raw) - _LAYER_KEYS
        missing = _REQUIRED_LAYER_KEYS - set(raw)
        if unknown or missing:
            detail = []
            if missing:
                detail.append("missing " + ", ".join(sorted(missing)))
            if unknown:
                detail.append("unknown " + ", ".join(sorted(unknown)))
            raise BoundsError(
                f"bounds gate failed [layer-fields]: layer #{idx + 1} "
                f"({'; '.join(detail)})")
        name = raw["name"]
        if not isinstance(name, str) or not name.strip():
            raise BoundsError(
                f"bounds gate failed [layer-name]: layer #{idx + 1} needs a "
                "non-empty 'name'")
        for dim in ("m", "n", "k"):
            val = raw[dim]
            if not _is_int(val) or val <= 0:
                raise BoundsError(
                    f"bounds gate failed [layer-shape]: layer {name!r} "
                    f"dimension {dim}={val!r} must be a positive integer")
        dt = raw["dtype_bytes"]
        if not _is_number(dt) or dt <= 0:
            raise BoundsError(
                f"bounds gate failed [dtype-bytes]: layer {name!r} "
                f"dtype_bytes={dt!r} must be > 0")
        cls = raw["class"]
        if not isinstance(cls, str) or cls not in ALLOWED_CLASSES:
            raise BoundsError(
                f"bounds gate failed [layer-class]: layer {name!r} "
                f"class={cls!r} must be one of "
                f"{', '.join(ALLOWED_CLASSES)}")
        count = raw.get("count", 1)
        if not _is_int(count) or count <= 0:
            raise BoundsError(
                f"bounds gate failed [layer-count]: layer {name!r} "
                f"count={count!r} must be a positive integer")
        layers.append({
            "name": name, "m": raw["m"], "n": raw["n"], "k": raw["k"],
            "dtype_bytes": float(dt), "class": cls, "count": count,
        })

    meta_blob = meta.get("model_blob_bytes")
    if blob_bytes is not None:
        blob = blob_bytes
        blob_source = "--model-blob-bytes"
    elif meta_blob is not None:
        blob = meta_blob
        blob_source = "metadata model_blob_bytes"
    else:
        raise BoundsError(
            "bounds gate failed [blob-size]: model blob size missing — "
            "supply --model-blob-bytes or model_blob_bytes in metadata")
    if not _is_int(blob) or blob <= 0:
        raise BoundsError(
            f"bounds gate failed [blob-size]: model blob bytes={blob!r} "
            "must be a positive integer")
    layer_bytes_sum = sum(
        l["count"] * l["m"] * l["n"] * l["k"] * l["dtype_bytes"]
        for l in layers)
    ratio = layer_bytes_sum / blob
    if not (BLOB_SIZE_RATIO_MIN <= ratio <= BLOB_SIZE_RATIO_MAX):
        raise BoundsError(
            f"bounds gate failed [blob-size]: sum(layer bytes)="
            f"{layer_bytes_sum:.0f} vs model blob={blob} (ratio "
            f"{ratio:.2f}, allowed [{BLOB_SIZE_RATIO_MIN:g}, "
            f"{BLOB_SIZE_RATIO_MAX:g}]) — fix layer list/dtype widths or "
            "--model-blob-bytes")
    return {
        "model": model,
        "clock_basis_hz": clock,
        "dram_bw_gbps": float(dram_bw) if dram_bw is not None else None,
        "model_blob_bytes": blob,
        "blob_source": blob_source,
        "layer_bytes_sum": layer_bytes_sum,
        "blob_ratio": ratio,
        "layers": layers,
    }


# --- floors ---------------------------------------------------------------

def tops_for_dtype_bytes(dtype_bytes):
    """Return (achievable TOPS, source note) for a byte width."""
    dt = float(dtype_bytes)
    if dt in TOPS_BY_DTYPE_BYTES:
        return TOPS_BY_DTYPE_BYTES[dt], TOPS_SOURCES_BY_DTYPE_BYTES[dt]
    return TOPS_BY_DTYPE_BYTES[1.0], TOPS_FALLBACK_SOURCE


def dram_floor_ms(m, n, k, dtype_bytes, dram_bw_gbps, fixed_overhead_ms=0.0):
    """DRAM floor in ms (CAND2-SPEC §Floors; weight bytes once per token)."""
    if not _is_number(dram_bw_gbps) or dram_bw_gbps <= 0:
        raise BoundsError(
            f"bounds gate failed [dram-bw]: denominator dram_bw_gbps="
            f"{dram_bw_gbps!r} must be > 0")
    if not _is_number(fixed_overhead_ms) or fixed_overhead_ms < 0:
        raise BoundsError(
            "bounds gate failed [fixed-overhead]: fixed_overhead_ms must "
            f"be non-negative, got {fixed_overhead_ms!r}")
    return (m * n * k * dtype_bytes) / (dram_bw_gbps * 1e6) + fixed_overhead_ms


def compute_floor_ms(m, n, k, tops_achievable, fixed_overhead_ms=0.0):
    """Compute floor in ms (CAND2-SPEC §Floors; 2*m*n*k FLOPs)."""
    if not _is_number(tops_achievable) or tops_achievable <= 0:
        raise BoundsError(
            f"bounds gate failed [tops]: denominator tops_achievable="
            f"{tops_achievable!r} must be > 0")
    if not _is_number(fixed_overhead_ms) or fixed_overhead_ms < 0:
        raise BoundsError(
            "bounds gate failed [fixed-overhead]: fixed_overhead_ms must "
            f"be non-negative, got {fixed_overhead_ms!r}")
    return (2.0 * m * n * k) / (tops_achievable * 1e9) + fixed_overhead_ms


# --- pure clusterer / matcher / verdict -----------------------------------

def cluster_durations(durations_ms, gap_fraction=CLUSTER_GAP_FRACTION):
    """1-D gap clustering (pure).

    Sort values and recursively split a cluster at its largest internal
    gap when that gap is > gap_fraction * that cluster's running range
    (max - min).  A split requires at least two values on each side (so
    singleton/tiny tail fragments are never split off).  Returns dicts
    sorted by median: values, n, median_ms, min_ms, max_ms, total_ms.
    """
    vals = []
    for v in durations_ms:
        if not _is_number(v):
            raise BoundsError(
                f"bounds gate failed [durations]: non-finite duration {v!r}")
        vals.append(float(v))
    if not vals:
        return []
    vals.sort()
    frac = float(gap_fraction)
    groups = []

    min_side = 2

    def _split(seq):
        if len(seq) < 2 * min_side:
            groups.append(seq)
            return
        rng = seq[-1] - seq[0]
        if rng <= 0:
            groups.append(seq)
            return
        max_gap = -1.0
        split_at = None
        for i in range(min_side, len(seq) - min_side + 1):
            gap = seq[i] - seq[i - 1]
            if gap > max_gap:
                max_gap = gap
                split_at = i
        if split_at is not None and max_gap > frac * rng * (1.0 + 1e-9):
            _split(seq[:split_at])
            _split(seq[split_at:])
        else:
            groups.append(seq)

    _split(vals)
    out = []
    for g in groups:
        out.append({
            "values": list(g),
            "n": len(g),
            "median_ms": float(statistics.median(g)),
            "min_ms": g[0],
            "max_ms": g[-1],
            "total_ms": float(sum(g)),
        })
    out.sort(key=lambda c: c["median_ms"])
    return out


def floor_plan(layers, dram_bw_gbps=DEFAULT_DRAM_BW_GBPS,
               fixed_overhead_ms=0.0):
    """Attach both floors to every modeled (gemv/gemm) layer."""
    plan = []
    for layer in layers:
        if layer["class"] not in MODELED_CLASSES:
            continue
        tops, tops_src = tops_for_dtype_bytes(layer["dtype_bytes"])
        dram = dram_floor_ms(
            layer["m"], layer["n"], layer["k"], layer["dtype_bytes"],
            dram_bw_gbps, fixed_overhead_ms)
        comp = compute_floor_ms(
            layer["m"], layer["n"], layer["k"], tops, fixed_overhead_ms)
        item = dict(layer)
        item.update({
            "dram_floor_ms": dram,
            "compute_floor_ms": comp,
            "binding_floor_ms": max(dram, comp),
            "binding": "DRAM" if dram >= comp else "compute",
            "tops_achievable": tops,
            "tops_source": tops_src,
        })
        plan.append(item)
    return plan


def match_clusters(clusters, plan):
    """Greedy |log R| matching, each cluster and layer used at most once.

    R is cluster median / binding floor (max of the two floors).  A pair
    is only a candidate when it is within MATCH_MAX_RATIO of the floor;
    distant clusters stay unmatched (no forced layer identity).  Returns
    a list of result dicts aligned with `clusters`, plus the unmatched
    plan entries under key `unmatched_layers` (attached to the return
    tuple (results, unmatched_layers)).
    """
    pairs = []
    for ci, cluster in enumerate(clusters):
        med = cluster["median_ms"]
        for li, layer in enumerate(plan):
            if med <= 0 or layer["binding_floor_ms"] <= 0:
                continue
            score = abs(math.log(med / layer["binding_floor_ms"]))
            if score <= MATCH_MAX_LOG_R:
                pairs.append((score, ci, li))
    pairs.sort(key=lambda t: (t[0], t[1], t[2]))
    used_c = set()
    used_l = set()
    assigned = {}
    for score, ci, li in pairs:
        if ci in used_c or li in used_l:
            continue
        used_c.add(ci)
        used_l.add(li)
        assigned[ci] = li
    results = []
    for ci, cluster in enumerate(clusters):
        item = dict(cluster)
        if ci in assigned:
            layer = plan[assigned[ci]]
            item["matched_layer"] = layer["name"]
            item["layer_class"] = layer["class"]
            item["r_mem"] = cluster["median_ms"] / layer["dram_floor_ms"]
            item["r_comp"] = cluster["median_ms"] / layer["compute_floor_ms"]
            item["r_binding"] = (
                cluster["median_ms"] / layer["binding_floor_ms"])
            item["dram_floor_ms"] = layer["dram_floor_ms"]
            item["compute_floor_ms"] = layer["compute_floor_ms"]
            item["binding"] = layer["binding"]
            item["match_score"] = abs(math.log(item["r_binding"]))
            arm, label = classify_cluster(
                item["r_mem"], item["r_comp"],
                layer["dram_floor_ms"], layer["compute_floor_ms"])
            item["arm"] = arm
            item["classification"] = label
        else:
            item["matched_layer"] = None
            item["r_mem"] = None
            item["r_comp"] = None
            item["r_binding"] = None
            item["dram_floor_ms"] = None
            item["compute_floor_ms"] = None
            item["binding"] = None
            item["arm"] = None
            item["classification"] = "unmatched"
        results.append(item)
    unmatched_layers = [
        plan[li]["name"] for li in range(len(plan)) if li not in used_l
    ]
    return results, unmatched_layers


def classify_cluster(r_mem, r_comp, dram_floor, compute_floor):
    """Per-cluster arm lookup (table-driven; one constant per arm)."""
    if (dram_floor >= compute_floor
            and 1.0 <= r_mem <= H1_MEM_BAND_MAX):
        return "H1", "DRAM-bound"
    if (compute_floor >= dram_floor
            and 1.0 <= r_comp <= H2_COMPUTE_BAND_MAX):
        return "H2", "compute-bound"
    if r_mem > H3_FLOOR_RATIO and r_comp > H3_FLOOR_RATIO:
        return "H3", "unexplained"
    return "unclassified", "unclassified"


def classify_aggregate(r_agg, sum_dram_ms, sum_compute_ms):
    """Aggregate per-token verdict arms (amendment v1.1 item 1/5)."""
    if r_agg is None:
        return "unclassified", "unclassified"
    if (sum_dram_ms >= sum_compute_ms
            and 1.0 <= r_agg <= H1_MEM_BAND_MAX):
        return "H1", "DRAM-bound"
    if (sum_compute_ms >= sum_dram_ms
            and 1.0 <= r_agg <= H2_COMPUTE_BAND_MAX):
        return "H2", "compute-bound"
    if r_agg > H3_FLOOR_RATIO:
        return "H3", "neither floor explains"
    return "unclassified", "unclassified"


def compute_verdict(results):
    """Per-band partition over CLASSIFIED arms only (amendment item 7).

    Unclassified matched time is reported separately, never as an arm.
    Unmatched clusters (arm None) are ignored here (they have no layer
    identity).  Strict >50% classified time selects a dominant arm;
    otherwise the classified partition is reported as mixed.
    """
    classified = [r for r in results if r.get("arm") in ("H1", "H2", "H3")]
    unclassified = [r for r in results if r.get("arm") == "unclassified"]
    total_time = sum(r["total_ms"] for r in classified)
    unclassified_time = sum(r["total_ms"] for r in unclassified)
    all_time = total_time + unclassified_time
    unclassified_info = {
        "time_ms": unclassified_time,
        "pct": (100.0 * unclassified_time / all_time) if all_time > 0 else 0.0,
        "clusters": len(unclassified),
    }
    if not classified or total_time <= 0:
        return {
            "arm": "unclassified",
            "label": "unclassified",
            "withheld": False,
            "reason": None,
            "matched_time_pct": 0.0,
            "r_weighted_mean": None,
            "partition": {},
            "unclassified": unclassified_info,
        }
    by_arm = {}
    for r in classified:
        arm = r["arm"]
        b = by_arm.setdefault(arm, {"time_ms": 0.0, "clusters": 0})
        b["time_ms"] += r["total_ms"]
        b["clusters"] += 1
    partition = {}
    for arm, b in by_arm.items():
        partition[arm] = {
            "time_ms": b["time_ms"],
            "pct": 100.0 * b["time_ms"] / total_time,
            "clusters": b["clusters"],
        }
    r_mean = sum(r["r_binding"] * r["total_ms"] for r in classified) / total_time
    dominant = None
    for arm in ("H1", "H2", "H3"):
        if partition.get(arm, {}).get("pct", 0.0) > VERDICT_DOMINANCE_PCT:
            dominant = arm
            break
    if dominant is not None:
        pct = partition[dominant]["pct"]
        labels = {
            "H1": "DRAM-bound",
            "H2": "compute-bound",
            "H3": "neither floor explains",
        }
        return {
            "arm": dominant,
            "label": labels[dominant],
            "withheld": False,
            "reason": None,
            "matched_time_pct": pct,
            "r_weighted_mean": r_mean,
            "partition": partition,
            "unclassified": unclassified_info,
        }
    return {
        "arm": "mixed",
        "label": "mixed — classified clusters split across arms",
        "withheld": False,
        "reason": None,
        "matched_time_pct": 0.0,
        "r_weighted_mean": r_mean,
        "partition": partition,
        "unclassified": unclassified_info,
    }


def detect_cycle_structure(jobs_ms, max_cycle=CYCLE_DETECT_MAX_K,
                           min_fraction=CYCLE_DETECT_MIN_FRACTION):
    """Detect a repeating serialization cycle on one lane.

    `jobs_ms` is a submission-ordered list of dicts with sent_ms/end_ms.
    A job is marked queued when its submission precedes the previous
    job's end; the boolean pattern repeats with the token cycle.  Returns
    {cycle_length_jobs, stagger_us, stagger_max_us, jobs, confidence} or
    None when no periodic pattern is present (report line, not a gate).
    """
    ordered = sorted(jobs_ms, key=lambda d: d.get("sent_ms", 0.0))
    n = len(ordered)
    if n < 4:
        return None
    queued = []
    for i, job in enumerate(ordered):
        if i == 0:
            queued.append(False)
        else:
            queued.append(job.get("sent_ms", 0.0)
                          < ordered[i - 1].get("end_ms", 0.0))
    if not any(queued):
        return None
    scores = {}
    for k in range(2, min(max_cycle, n // 2) + 1):
        compare = n - k
        if compare <= 0:
            continue
        matches = sum(1 for i in range(k, n) if queued[i] == queued[i - k])
        scores[k] = matches / compare
    if not scores:
        return None
    best = max(scores.values())
    if best < min_fraction:
        return None
    # prefer the smallest period that is essentially as good as the best
    k = min(k for k, sc in scores.items() if sc >= best - 0.02)
    deltas = [
        ordered[i].get("sent_ms", 0.0) - ordered[i - 1].get("sent_ms", 0.0)
        for i in range(1, n) if queued[i]
    ]
    if not deltas:
        return None
    deltas.sort()
    mid = len(deltas) // 2
    med = (deltas[mid] if len(deltas) % 2
           else (deltas[mid - 1] + deltas[mid]) / 2)
    return {
        "cycle_length_jobs": k,
        "stagger_us": med * 1000.0,
        "stagger_max_us": deltas[-1] * 1000.0,
        "jobs": n,
        "confidence": scores[k],
    }


def build_residual_path(capture, fixed_overhead_ms=0.0):
    """Capture-aware H3 residual suspects (amendment item 6).

    Only instruments this capture actually carries are listed, each with
    the cited event/sample counts.  `capture` keys (all optional):
    sidecar_present, clock_samples, mbox_events {name: count},
    correlated_window, debug_points, phases.
    """
    cap = capture or {}
    mbox = cap.get("mbox_events") or {}
    set_tail = int(mbox.get("mbox_set_tail", 0) or 0)
    set_head = int(mbox.get("mbox_set_head", 0) or 0)
    rx_worker = int(mbox.get("mbox_rx_worker", 0) or 0)
    irq = int(mbox.get("mbox_irq_handle", 0) or 0)
    mbox_total = set_tail + set_head + rx_worker + irq
    correlated = bool(cap.get("correlated_window"))
    clock_samples = int(cap.get("clock_samples", 0) or 0)
    debug_points = int(cap.get("debug_points", 0) or 0)
    lines = []
    if set_tail or rx_worker:
        lines.append(
            "firmware execution inside ERT — E4 firmware bracket: "
            f"mbox set_tail {set_tail}, rx_worker {rx_worker}, irq {irq}; "
            f"correlated window {'present' if correlated else 'absent'}"
            + (" (run --phases --correlated)"
               if correlated and not cap.get("phases") else ""))
    overhead_state = (
        f"optional fixed-overhead term ON ({fixed_overhead_ms * 1000:g} µs/layer)"
        if fixed_overhead_ms > 0 else
        "optional fixed-overhead term OFF")
    lines.append(
        "per-job fixed overhead — CAND-5 overhead intercept (not yet "
        f"implemented; {overhead_state})")
    if mbox_total:
        lines.append(
            "mailbox IPC queueing — mbox events in capture: "
            f"set_tail {set_tail}, set_head {set_head}, rx_worker "
            f"{rx_worker}, irq {irq}")
    if cap.get("sidecar_present") and clock_samples > 0:
        lines.append(
            "clock throttling — power sidecar present, "
            f"{clock_samples} NPU clock samples")
    if debug_points > 0:
        lines.append(
            "driver scheduling gaps — "
            f"{debug_points} amdxdna_debug_point events in capture")
    return lines


def format_name_list(names, cap=UNMATCHED_LAYER_DISPLAY_CAP):
    """Bounded name list for text output (cap + 'and N more')."""
    names = list(names or [])
    if len(names) <= cap:
        return ", ".join(names)
    return ", ".join(names[:cap]) + f" and {len(names) - cap} more"


def _fmt_num(v, spec=".2f"):
    return "n/a" if v is None else format(v, spec)


def _assumptions(meta, dram_bw, dram_bw_source, clock_line, plan,
                 fixed_overhead_ms):
    used_tops = {}
    for layer in plan:
        key = str(layer["dtype_bytes"])
        if key not in used_tops:
            used_tops[key] = (
                f"dtype_bytes={key}: {layer['tops_achievable']:g} TOPS "
                f"({layer['tops_source']})"
            )
    overhead_line = (
        "fixed-overhead additive term is OFF (--fixed-overhead-us not given)"
        if fixed_overhead_ms == 0 else
        f"fixed-overhead additive term ON: {fixed_overhead_ms * 1000:g} µs "
        "per layer ([9] §4 ~3 µs/tile-class reference)"
    )
    lines = [
        f"BW {dram_bw:g} GB/s ({dram_bw_source})",
        clock_line,
        "weights-read floor only, activations omitted (R biased down)",
        "weights not cacheable: L2 4 MB vs model >= 0.5 GB [2]/[6]",
        ("primary verdict: aggregate per-token R_agg = T_token / "
         "sum_floors (count: weighted); T_token source priority: "
         "telemetry (sum decode_duration_s / sum completion_tokens, "
         "only when every correlated request has telemetry), else "
         "de-queued device time / completion tokens (span-dequeued), "
         "else prior span behavior (span-raw); de-queued job durations "
         "only"),
        ("thresholds pre-registered: H1/H2 band 1.0–"
         f"{H1_MEM_BAND_MAX:g}, H3 R_agg > {H3_FLOOR_RATIO:g}, "
         f"per-band dominance > {VERDICT_DOMINANCE_PCT:g}% classified time "
         "(CAND2-SPEC §Decision rule + amendment v1.1)"),
        ("clusters: 1-D gaps on de-queued durations, split at >= "
         f"{CLUSTER_GAP_FRACTION:.0%} of the cluster running range "
         "(single knob, fingerprints only — a cluster is not a layer)"),
        ("floors omit firmware, DRAM latency, NoC, and per-job fixed "
         "overhead unless disclosed above"),
        ("tok/s gate: withhold only when observed is FASTER than the floor "
         f"(observed/predicted > {TOK_S_GATE_FACTOR:g}x, R_agg < "
         f"{1.0 / TOK_S_GATE_FACTOR:g}); slower than floor is H3"),
        overhead_line,
    ]
    if used_tops:
        lines.append("TOPS_achievable basis: " + "; ".join(used_tops.values()))
    if meta.get("clock_basis_hz") is not None:
        lines.append(
            f"clock_basis_hz metadata override: {meta['clock_basis_hz']:g} Hz")
    if any(l.get("count", 1) != 1 for l in plan):
        lines.append(
            "layer instance counts: "
            + ", ".join(f"{l['name']} x{l['count']}"
                        for l in plan if l.get("count", 1) != 1))
    return lines


def analyze_bound(meta_text, durations_ms, *, blob_bytes=None,
                  observed_tok_s=None, fixed_overhead_ms=0.0,
                  clock_p50_mhz=None, meta_file=None,
                  completion_tokens=None, device_time_ms=None,
                  decode_jobs=None, capture=None, serialization=None,
                  telemetry_decode_ms=None, telemetry_note=None):
    """Full pure pipeline: metadata gates -> de-queued bands -> per-token
    floors -> aggregate R_agg verdict -> structural gate (per-band detail)
    -> tok/s gate -> disclosure dict (amendment v1.1)."""
    if not _is_number(fixed_overhead_ms) or fixed_overhead_ms < 0:
        raise BoundsError(
            "bounds gate failed [fixed-overhead]: --fixed-overhead-us must "
            f"be non-negative, got {fixed_overhead_ms * 1000:g} µs")
    meta = parse_metadata(meta_text)
    cfg = validate_metadata(meta, blob_bytes)
    dram_bw = cfg["dram_bw_gbps"] or DEFAULT_DRAM_BW_GBPS
    dram_bw_source = (
        "metadata dram_bw_gbps override"
        if cfg["dram_bw_gbps"] is not None else DRAM_BW_SOURCE
    )
    plan = floor_plan(cfg["layers"], dram_bw, fixed_overhead_ms)
    unmodeled = [
        l["name"] for l in cfg["layers"] if l["class"] not in MODELED_CLASSES
    ]
    modeled_layers_per_token = sum(int(l.get("count", 1)) for l in plan)
    sum_dram_ms = sum(l.get("count", 1) * l["dram_floor_ms"] for l in plan)
    sum_compute_ms = sum(
        l.get("count", 1) * l["compute_floor_ms"] for l in plan)
    per_token_floor_ms = sum(
        l.get("count", 1) * l["binding_floor_ms"] for l in plan)
    if per_token_floor_ms <= 0:
        per_token_floor_ms = None

    clusters = cluster_durations(durations_ms)
    if completion_tokens is not None and completion_tokens > 0:
        tokens = float(completion_tokens)
    else:
        tokens = None
    if tokens is not None and decode_jobs is not None:
        jobs_per_token = decode_jobs / tokens
    elif tokens is not None and durations_ms:
        jobs_per_token = len(durations_ms) / tokens
    else:
        jobs_per_token = None
    structural_passed = (
        jobs_per_token is not None
        and modeled_layers_per_token > 0
        and jobs_per_token >= modeled_layers_per_token
    )
    bundled_message = None
    if not structural_passed:
        shown = "jobs/token unknown" if jobs_per_token is None else (
            f"{jobs_per_token:.2f}")
        bundled_message = (
            f"bundled: {shown} jobs/token < {modeled_layers_per_token} "
            "layers/token — per-layer matching not applicable")

    if structural_passed:
        results, unmatched_layers = match_clusters(clusters, plan)
    else:
        results = []
        unmatched_layers = [l["name"] for l in plan]

    matched_total = sum(r["total_ms"] for r in results
                        if r.get("matched_layer") is not None)
    bands = []
    for r in results:
        band = {
            "median_ms": r["median_ms"],
            "min_ms": r["min_ms"],
            "max_ms": r["max_ms"],
            "n": r["n"],
            "total_ms": r["total_ms"],
            "matched_layer": r["matched_layer"],
            "r_mem": r["r_mem"],
            "r_comp": r["r_comp"],
            "r_binding": r["r_binding"],
            "binding": r["binding"],
            "arm": r["arm"],
            "classification": r["classification"],
            "matched_share_pct": (
                100.0 * r["total_ms"] / matched_total
                if r["matched_layer"] is not None and matched_total > 0
                else None),
        }
        bands.append(band)
    if not structural_passed:
        # keep band medians for the de-queued distribution, but no
        # cluster->layer identity is claimed
        bands = []
        for c in clusters:
            bands.append({
                "median_ms": c["median_ms"],
                "min_ms": c["min_ms"],
                "max_ms": c["max_ms"],
                "n": c["n"],
                "total_ms": c["total_ms"],
                "matched_layer": None,
                "r_mem": None,
                "r_comp": None,
                "r_binding": None,
                "binding": None,
                "arm": None,
                "classification": "bundled",
                "matched_share_pct": None,
            })
    matched_count = sum(1 for b in bands if b["matched_layer"] is not None)
    matched_time_total = matched_total

    # --- aggregate per-token verdict (primary) ---------------------------
    # CAND-2 amendment v1.2: T_token source priority is per-capture:
    # telemetry (all requests carry decode_duration_s) -> de-queued
    # device time -> prior span behavior.
    t_token_ms = None
    t_token_note = None
    if tokens is None:
        t_token_source = "span-raw"
    elif (telemetry_decode_ms is not None
          and _is_number(telemetry_decode_ms)
          and telemetry_decode_ms > 0):
        t_token_source = "telemetry"
        t_token_ms = float(telemetry_decode_ms) / tokens
    else:
        t_token_source = "span-dequeued"
        t_token_note = telemetry_note or (
            "no request decode telemetry — using de-queued device time")
        if device_time_ms is None and durations_ms:
            device_time_ms = sum(float(d) for d in durations_ms)
        if device_time_ms is not None:
            t_token_ms = float(device_time_ms) / tokens
    observed_input = observed_tok_s
    predicted_tok_s = (
        1000.0 / per_token_floor_ms if per_token_floor_ms else None)
    r_agg = None
    aggregate = {
        "t_token_ms": t_token_ms,
        "t_token_source": t_token_source,
        "t_token_note": t_token_note,
        "dram_floor_ms": sum_dram_ms,
        "compute_floor_ms": sum_compute_ms,
        "floor_ms": per_token_floor_ms,
        "r_agg": None,
        "arm": None,
        "label": None,
        "withheld": False,
        "reason": None,
    }
    if tokens is None:
        verdict = {
            "arm": "withheld",
            "label": f"withheld — {NO_TOKEN_COUNT_REASON}",
            "withheld": True,
            "reason": NO_TOKEN_COUNT_REASON,
            "r_agg": None,
            "t_token_ms": None,
            "floor_ms": per_token_floor_ms,
            "partition": {},
        }
    elif t_token_ms is None or per_token_floor_ms is None:
        verdict = {
            "arm": "withheld",
            "label": f"withheld — {NO_DEVICE_TIME_REASON}",
            "withheld": True,
            "reason": NO_DEVICE_TIME_REASON,
            "r_agg": None,
            "t_token_ms": t_token_ms,
            "floor_ms": per_token_floor_ms,
            "partition": {},
        }
    else:
        r_agg = t_token_ms / per_token_floor_ms
        arm, label = classify_aggregate(
            r_agg, sum_dram_ms, sum_compute_ms)
        verdict = {
            "arm": arm,
            "label": label,
            "withheld": False,
            "reason": None,
            "r_agg": r_agg,
            "t_token_ms": t_token_ms,
            "floor_ms": per_token_floor_ms,
            "partition": {},
        }
        aggregate.update({
            "r_agg": r_agg, "arm": arm, "label": label,
            "withheld": False, "reason": None,
        })

    # secondary per-band verdict only when structural gate passed
    band_verdict = None
    if structural_passed and results:
        band_verdict = compute_verdict(results)

    # --- tok/s cross-anchor + gate (direction fixed, item 5) -------------
    effective_observed = observed_input
    observed_source = "requests" if observed_input is not None else None
    if effective_observed is None and t_token_ms and t_token_ms > 0:
        effective_observed = 1000.0 / t_token_ms
        observed_source = "device-time derived"
    ratio = None
    observed_over_predicted = None
    within_gate = None
    gate_note = None
    if (tokens is not None and predicted_tok_s is not None
            and effective_observed is not None and effective_observed > 0):
        ratio = predicted_tok_s / effective_observed
        observed_over_predicted = effective_observed / predicted_tok_s
        # withhold ONLY when observed is faster than the floor by >2x
        # (observed/predicted > 2, equivalently predicted/observed < 0.5)
        gate_triggered = observed_over_predicted > TOK_S_GATE_FACTOR
        within_gate = not gate_triggered
        if gate_triggered:
            gate_note = (
                f"OUTSIDE gate: observed faster than floor by "
                f">{TOK_S_GATE_FACTOR:g}x — {METADATA_SUSPECT_REASON}")
            prior = verdict
            verdict = {
                "arm": "withheld",
                "label": METADATA_SUSPECT_REASON,
                "withheld": True,
                "reason": METADATA_SUSPECT_REASON,
                "r_agg": prior.get("r_agg"),
                "t_token_ms": prior.get("t_token_ms"),
                "floor_ms": prior.get("floor_ms"),
                "partition": prior.get("partition", {}),
                "suppressed_arm": prior.get("arm"),
            }
            aggregate.update({
                "arm": "withheld",
                "label": METADATA_SUSPECT_REASON,
                "withheld": True,
                "reason": METADATA_SUSPECT_REASON,
            })
        else:
            gate_note = "within gate"
    elif tokens is None:
        gate_note = NO_TOKEN_COUNT_REASON
    elif predicted_tok_s is None:
        gate_note = "no modeled layers — predicted tok/s unavailable"
    elif effective_observed is None:
        gate_note = "observed tok/s unavailable (pass --correlated with SSE)"

    # capture-aware residual path only for a standing H3 verdict
    if verdict["arm"] == "H3":
        verdict["residual_path"] = build_residual_path(
            capture, fixed_overhead_ms)
        verdict["residual_capture"] = dict(capture or {})

    if cfg["clock_basis_hz"] is not None:
        clock_line = (
            f"clocks: metadata override clock_basis_hz="
            f"{cfg['clock_basis_hz']:g} Hz")
    elif clock_p50_mhz is not None:
        clock_line = f"clocks from sidecar (p50 {clock_p50_mhz:g} MHz)"
    else:
        clock_line = (
            "clocks: no sidecar clock samples — TOPS basis used uncorrected")

    used_tops = {}
    for layer in plan:
        key = str(layer["dtype_bytes"])
        if key not in used_tops:
            used_tops[key] = {
                "tops_achievable": layer["tops_achievable"],
                "source": layer["tops_source"],
            }
    assumptions = _assumptions(
        meta, dram_bw, dram_bw_source, clock_line, plan,
        fixed_overhead_ms)

    constants = {
        "dram_bw_gbps": dram_bw,
        "dram_bw_source": dram_bw_source,
        "dram_bw_default_gbps": DEFAULT_DRAM_BW_GBPS,
        "tops_by_dtype_used": used_tops,
        "dram_floor_formula": DRAM_FLOOR_FORMULA,
        "compute_floor_formula": COMPUTE_FLOOR_FORMULA,
        "thresholds": {
            "h1_mem_band_max": H1_MEM_BAND_MAX,
            "h2_compute_band_max": H2_COMPUTE_BAND_MAX,
            "h3_floor_ratio": H3_FLOOR_RATIO,
            "dominance_time_pct": VERDICT_DOMINANCE_PCT,
            "tok_s_gate_factor": TOK_S_GATE_FACTOR,
            "match_max_ratio": MATCH_MAX_RATIO,
            "cluster_gap_fraction": CLUSTER_GAP_FRACTION,
            "blob_size_ratio_min": BLOB_SIZE_RATIO_MIN,
            "blob_size_ratio_max": BLOB_SIZE_RATIO_MAX,
            "cycle_detect_min_fraction": CYCLE_DETECT_MIN_FRACTION,
        },
        "fixed_overhead_us": fixed_overhead_ms * 1000.0,
        "fixed_overhead_enabled": fixed_overhead_ms > 0,
        "verdict_rule": (
            "R_agg = T_token / sum_floors(full declared layer set incl "
            "count); H1 iff sum(DRAM) >= sum(compute) and R in [1.0,1.5]; "
            "H2 symmetric; H3 iff R > 2.0; else unclassified. Withhold "
            "only if observed > 2x predicted floor tok/s (R_agg < 0.5)"
        ),
    }
    return {
        "model": cfg["model"],
        "meta_file": meta_file,
        "model_meta": meta_text,
        "model_blob_bytes": cfg["model_blob_bytes"],
        "blob_source": cfg["blob_source"],
        "blob_ratio": cfg["blob_ratio"],
        "durations_source": (
            "de-queued per-job execution time: end_i - max(sent_i, "
            "end_prev_same_lane) over complete sent->fence device brackets"),
        "t_token_ms": t_token_ms,
        "t_token_source": t_token_source,
        "t_token_note": t_token_note,
        "clusters": {
            "n": len(bands),
            "matched": matched_count,
            "unmatched": len(bands) - matched_count,
        },
        "layers": {
            "n": len(plan),
            "instances_per_token": modeled_layers_per_token,
            "matched": len(plan) - len(unmatched_layers),
            "unmatched": unmatched_layers,
            "unmodeled_other": unmodeled,
        },
        "floors": {
            "per_token_dram_ms": sum_dram_ms,
            "per_token_compute_ms": sum_compute_ms,
            "per_token_binding_ms": per_token_floor_ms,
        },
        "aggregate": aggregate,
        "structural_gate": {
            "passed": structural_passed,
            "bundled": not structural_passed,
            "jobs_per_token": jobs_per_token,
            "layers_per_token": modeled_layers_per_token,
            "message": bundled_message,
        },
        "bands": bands,
        "band_verdict": band_verdict,
        "verdict": verdict,
        "serialization": serialization,
        "tok_s": {
            "predicted": predicted_tok_s,
            "observed": observed_input,
            "effective_observed": effective_observed,
            "observed_source": observed_source,
            "ratio": ratio,
            "observed_over_predicted": observed_over_predicted,
            "within_gate": within_gate,
            "gate_factor": TOK_S_GATE_FACTOR,
            "gate_rule": (
                "withhold only if observed > 2x predicted floor tok/s "
                "(observed faster than floor; R_agg < 0.5)"),
            "per_token_floor_ms": per_token_floor_ms,
            "note": gate_note,
        },
        "constants": constants,
        "assumptions": assumptions,
    }


def observed_tok_s_from_requests(requests):
    """Token-time-weighted observed tok/s from correlate requests."""
    total_tokens = 0.0
    total_token_time = 0.0
    for r in requests or []:
        tokens = r.get("completion_tokens")
        tok_s = r.get("tok_per_s")
        if not (_is_number(tokens) and tokens > 0):
            continue
        if _is_number(tok_s) and tok_s > 0:
            total_tokens += tokens
            total_token_time += tokens / tok_s
    if total_tokens <= 0 or total_token_time <= 0:
        return None
    return total_tokens / total_token_time
