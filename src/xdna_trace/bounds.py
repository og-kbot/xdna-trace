"""Metadata-driven bound classification (docs/CAND2-SPEC.md).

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
H1_MEM_BAND_MAX = 1.5                # H1: R_mem in [1.0, 1.5]
H2_COMPUTE_BAND_MAX = 1.5            # H2: R_comp in [1.0, 1.5]
H3_FLOOR_RATIO = 2.0                 # H3: R > 2.0 vs BOTH floors
VERDICT_DOMINANCE_PCT = 50.0         # time-weighted majority (>50%)
TOK_S_GATE_FACTOR = 2.0              # disagreement >2x withholds verdict

ALLOWED_CLASSES = ("gemv", "gemm", "other")
MODELED_CLASSES = ("gemv", "gemm")
_ALLOWED_TOP_KEYS = {
    "model", "clock_basis_hz", "dram_bw_gbps", "model_blob_bytes", "layers",
}
_LAYER_KEYS = {"name", "m", "n", "k", "dtype_bytes", "class"}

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
        missing = _LAYER_KEYS - set(raw)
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
        layers.append({
            "name": name, "m": raw["m"], "n": raw["n"], "k": raw["k"],
            "dtype_bytes": float(dt), "class": cls,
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
        l["m"] * l["n"] * l["k"] * l["dtype_bytes"] for l in layers)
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
    return (m * n * k * dtype_bytes) / (dram_bw_gbps * 1e6) + fixed_overhead_ms


def compute_floor_ms(m, n, k, tops_achievable, fixed_overhead_ms=0.0):
    """Compute floor in ms (CAND2-SPEC §Floors; 2*m*n*k FLOPs)."""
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

    R is cluster median / binding floor (max of the two floors).  Returns
    a list of result dicts aligned with `clusters`, plus the unmatched
    plan entries under key `unmatched_layers` (attached to the return
    tuple (results, unmatched_layers)).
    """
    pairs = []
    for ci, cluster in enumerate(clusters):
        med = cluster["median_ms"]
        for li, layer in enumerate(plan):
            if med <= 0 or layer["binding_floor_ms"] <= 0:
                score = float("inf")
            else:
                score = abs(math.log(med / layer["binding_floor_ms"]))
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


def compute_verdict(results):
    """Aggregate matched clusters into H1/H2/H3/mixed by time weight.

    `results` are matched cluster dicts from match_clusters (unmatched
    ones have arm None and are ignored).  Strict >50% matched-cluster
    time selects an arm; otherwise the partition is reported as mixed.
    """
    matched = [r for r in results if r.get("arm") is not None]
    total_time = sum(r["total_ms"] for r in matched)
    if not matched or total_time <= 0:
        return {
            "arm": "withheld",
            "label": "withheld — no matched clusters",
            "withheld": False,
            "reason": "no matched clusters",
            "matched_time_pct": 0.0,
            "r_weighted_mean": None,
            "partition": {},
        }
    by_arm = {}
    for r in matched:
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
    r_mean = sum(r["r_binding"] * r["total_ms"] for r in matched) / total_time
    # dominant arm if strictly > VERDICT_DOMINANCE_PCT of matched time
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
        }
    return {
        "arm": "mixed",
        "label": "mixed — clusters split across arms",
        "withheld": False,
        "reason": None,
        "matched_time_pct": 0.0,
        "r_weighted_mean": r_mean,
        "partition": partition,
    }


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
        ("thresholds pre-registered: H1/H2 band 1.0–"
         f"{H1_MEM_BAND_MAX:g}, H3 R > {H3_FLOOR_RATIO:g} vs both floors, "
         f"dominance > {VERDICT_DOMINANCE_PCT:g}% matched time "
         "(CAND2-SPEC §Decision rule)"),
        ("clusters: 1-D gaps, split at >= "
         f"{CLUSTER_GAP_FRACTION:.0%} of the cluster running range "
         "(single knob, fingerprints only — a cluster is not a layer)"),
        ("floors omit firmware, DRAM latency, NoC, and per-job fixed "
         "overhead unless disclosed above"),
        overhead_line,
    ]
    if used_tops:
        lines.append("TOPS_achievable basis: " + "; ".join(used_tops.values()))
    if meta.get("clock_basis_hz") is not None:
        lines.append(
            f"clock_basis_hz metadata override: {meta['clock_basis_hz']:g} Hz")
    return lines


def analyze_bound(meta_text, durations_ms, *, blob_bytes=None,
                  observed_tok_s=None, fixed_overhead_ms=0.0,
                  clock_p50_mhz=None, clock_basis_hz=None,
                  meta_file=None):
    """Full pure pipeline: metadata gates -> clusters -> floors -> match
    -> verdict -> tok/s cross-anchor -> disclosure dict."""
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
    clusters = cluster_durations(durations_ms)
    results, unmatched_layers = match_clusters(clusters, plan)

    # matched-time shares for band report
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
    matched_count = sum(1 for b in bands if b["matched_layer"] is not None)
    matched_time_total = matched_total

    verdict = compute_verdict(results)
    if verdict["arm"] == "H3":
        verdict["residual_path"] = [
            "firmware execution inside ERT — E4 firmware bracket (run "
            "--phases with --correlated)",
            "per-job fixed overhead — CAND-5 overhead intercept (not yet "
            "implemented; optional fixed-overhead term is a disclosed probe)",
            "mailbox IPC queueing — mbox tail/head/IRQ events in this trace",
            "clock throttling — power sidecar npu_clk_mhz samples",
            "driver scheduling gaps — debug_point run gaps in this trace",
        ]

    # tok/s cross-anchor: sum of per-layer binding floors over the
    # per-token layer set -> predicted tok/s
    if plan:
        per_token_floor_ms = sum(l["binding_floor_ms"] for l in plan)
        predicted_tok_s = (
            1000.0 / per_token_floor_ms if per_token_floor_ms > 0 else None)
    else:
        per_token_floor_ms = None
        predicted_tok_s = None
    ratio = None
    within_gate = None
    gate_note = None
    if predicted_tok_s is not None and observed_tok_s is not None \
            and observed_tok_s > 0:
        ratio = predicted_tok_s / observed_tok_s
        within_gate = (1.0 / TOK_S_GATE_FACTOR <= ratio
                       <= TOK_S_GATE_FACTOR)
        if within_gate:
            gate_note = "within gate"
        else:
            gate_note = (
                f"OUTSIDE gate >{TOK_S_GATE_FACTOR:g}x — "
                "metadata suspect — bound claims withheld")
            verdict = {
                "arm": "withheld",
                "label": "metadata suspect — bound claims withheld",
                "withheld": True,
                "reason": "metadata suspect — bound claims withheld",
                "matched_time_pct": verdict.get("matched_time_pct", 0.0),
                "r_weighted_mean": verdict.get("r_weighted_mean"),
                "partition": verdict.get("partition", {}),
                "withheld_verdict": verdict,
            }
    elif predicted_tok_s is not None and observed_tok_s is None:
        gate_note = "observed tok/s unavailable (pass --correlated with SSE)"
    elif predicted_tok_s is None:
        gate_note = "no modeled layers — predicted tok/s unavailable"

    if cfg["clock_basis_hz"] is not None:
        clock_line = (
            f"clocks: metadata override clock_basis_hz="
            f"{cfg['clock_basis_hz']:g} Hz")
    elif clock_p50_mhz is not None:
        clock_line = f"clocks from sidecar (p50 {clock_p50_mhz:g} MHz)"
    elif clock_basis_hz is not None:
        clock_line = f"clocks from sidecar (p50 {clock_basis_hz:g} MHz)"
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
            "cluster_gap_fraction": CLUSTER_GAP_FRACTION,
            "blob_size_ratio_min": BLOB_SIZE_RATIO_MIN,
            "blob_size_ratio_max": BLOB_SIZE_RATIO_MAX,
        },
        "fixed_overhead_us": fixed_overhead_ms * 1000.0,
        "fixed_overhead_enabled": fixed_overhead_ms > 0,
    }
    return {
        "model": cfg["model"],
        "meta_file": meta_file,
        "model_meta": meta_text,
        "model_blob_bytes": cfg["model_blob_bytes"],
        "blob_source": cfg["blob_source"],
        "blob_ratio": cfg["blob_ratio"],
        "durations_source": (
            "complete sent->fence device brackets (fence-keyed grouping "
            "shared with split)"),
        "clusters": {
            "n": len(bands),
            "matched": matched_count,
            "unmatched": len(bands) - matched_count,
        },
        "layers": {
            "n": len(plan),
            "matched": len(plan) - len(unmatched_layers),
            "unmatched": unmatched_layers,
            "unmodeled_other": unmodeled,
        },
        "bands": bands,
        "verdict": verdict,
        "tok_s": {
            "predicted": predicted_tok_s,
            "observed": observed_tok_s,
            "ratio": ratio,
            "within_gate": within_gate,
            "gate_factor": TOK_S_GATE_FACTOR,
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
