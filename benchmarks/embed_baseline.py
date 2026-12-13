#!/usr/bin/env python3
"""Embeddings baseline per PROTOCOL-COMPARISON.md Amendment v0.9.1
(WO-3). Three backends x batch {1,4,8}; metrics docs/sec and mJ/doc.

Discipline is REUSED from cpu_baseline.py, not reimplemented: wrap-
aware RAPL package-0 deltas, one continuous sampler per trial,
baseline window before each trial, warmup trial 0 (run + discarded,
always), trim at boundary (b) only after the request phase ends,
failures recorded as data. The NPU column swaps the counter, not the
discipline: amdxdna driver plane via xdna_trace.power (PowerSampler +
public energy_mj trapezoid — the same integration correlate.py uses),
per the amendment's asymmetric-plane statement.

Batch-B trial semantics: the 10 corpus docs are sent as ceil(10/B)
CONCURRENT requests of B inputs each (threads). Wall scaling of that
burst re-checks the FLM serial-concurrency finding (pre-registered in
the amendment; verdict recorded either way).

Cosine spot-check mode (--spot) captures the 10-doc embedding set for
the given backend (batch-1 requests, outside energy measurement);
--cosine-check compares saved sets offline against the CPU reference.

One llama-server live at a time: CPU/iGPU servers are started/stopped
by the caller (embed-servers.sh) around each --backend invocation.
"""
import argparse
import concurrent.futures
import importlib.util
import json
import math
import pathlib
import statistics
import sys
import threading
import time
import urllib.request

_bench = pathlib.Path(__file__).parent


def _load_cpu_baseline():
    spec = importlib.util.spec_from_file_location(
        "cpu_baseline", _bench / "cpu_baseline.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cb = _load_cpu_baseline()

sys.path.insert(0, str(_bench.parent / "src"))
from xdna_trace import power as xpower  # noqa: E402

DOCS_DIR = _bench / "demo-data"
N_DOCS = 10
BATCHES = [1, 4, 8]
TAIL_S = 15          # embeddings trials are seconds, not minutes
BASE_S = cb.BASE_S   # 10 s pre-trial baseline window (unchanged)
GAP_S = cb.GAP_S

BACKENDS = {
    "npu": {"url": "http://127.0.0.1:13305/v1/embeddings",
            "model": "embed-gemma:300m (FLM)",
            "model_api": "embed-gemma-300m-FLM",
            "plane": "amdxdna driver plane (asymmetric; excludes "
                     "CPU/SoC orchestration)"},
    "cpu": {"url": "http://127.0.0.1:13308/v1/embeddings",
            "model": "embeddinggemma-300M-Q8_0.gguf (CPU llama.cpp)",
            "model_api": None,
            "plane": "RAPL package-0 (shared with the iGPU column)"},
    "igpu": {"url": "http://127.0.0.1:13309/v1/embeddings",
             "model": "embeddinggemma-300M-Q8_0.gguf (Vulkan -ngl 99)",
             "model_api": None,
             "plane": "RAPL package-0 (shared with the CPU column)"},
}
GGUF_SHA256 = ("b5ce9d77a3fc4b3b39ccb5643c36777911cc4eb46a66962"
               "eadfa3f5f60490d63")


def load_docs(docs_dir=DOCS_DIR):
    """The exact summarization-payload corpus, unmodified."""
    docs = sorted(pathlib.Path(docs_dir).glob("transcript-*.txt"))
    assert len(docs) == N_DOCS, f"expected {N_DOCS} transcripts"
    return [p.read_text() for p in docs]


def partition(n_docs, batch):
    """Indices per concurrent request for a batch-B burst."""
    return [list(range(k, min(k + batch, n_docs)))
            for k in range(0, n_docs, batch)]


def embed_once(url, model, texts, timeout=300):
    body = {"input": texts}
    if model:
        body["model"] = model
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    return data, time.monotonic() - t0


def burst(url, model, groups):
    """Send the groups concurrently; returns (per-request dims or error,
    wall_s). Failures are data: one failed request marks the trial."""
    dims = [None] * len(groups)

    def one(i, texts):
        try:
            data, _ = embed_once(url, model, texts)
            dims[i] = [len(e["embedding"]) for e in data["data"]]
        except Exception as e:                      # noqa: BLE001
            body = ""
            if hasattr(e, "read"):
                try:
                    body = e.read().decode()[:300]
                except Exception:                   # noqa: BLE001
                    pass
            dims[i] = f"error: {e} :: {body}"

    t0 = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(
            max_workers=len(groups)) as ex:
        list(ex.map(lambda g: one(g[0], g[1]), enumerate(groups)))
    return dims, time.monotonic() - t0


# ---------- NPU column: amdxdna plane, same discipline ----------

def npu_trial(url, model_api, groups):
    """amdxdna driver plane via the public PowerSampler API; the trim
    rule mirrors trim_and_energy's threshold + 5 s structure on the
    mW series."""
    sampler = xpower.PowerSampler()
    sampler.start()
    time.sleep(BASE_S)
    t_start = time.monotonic()
    dims, wall = burst(url, model_api, groups)
    t_req_end = time.monotonic() - t_start
    time.sleep(TAIL_S)
    sampler.stop()
    samples = sorted((s["t_mono_ns"] / 1e9, s["power_mw"])
                     for s in sampler.samples if "power_mw" in s)
    idle_mw = statistics.median(
        [p for t, p in samples if t < t_start]) \
        if any(t < t_start for t, _ in samples) else None
    thr = (max(idle_mw * 1.1, idle_mw + 30) if idle_mw is not None
           else None)
    t_cut = None
    if thr is not None:
        for t, p in samples:
            if t - t_start <= t_req_end + 2:
                continue
            following = [x for x in samples
                         if t <= x[0] <= t + 5 and x[1] <= thr]
            if len(following) >= 2:
                t_cut = t
                break
    capped = t_cut is not None
    t_cut = t_cut or (samples[-1][0] if samples else t_start)
    mJ = xpower.energy_mj(
        [(t * 1e6, p) for t, p in samples],          # s -> µs
        t_start * 1e6, t_cut * 1e6) if len(samples) >= 2 else None
    return {"plane_mJ": mJ, "idle_mw": idle_mw,
            "t_cut_s": round(t_cut - t_start, 1), "capped": capped,
            "dims": dims, "wall_s": round(wall, 3),
            "t_req_end_s": round(t_req_end, 1)}


# ---------- CPU / iGPU columns: RAPL package-0, as before ----------

def rapl_trial(url, model_api, groups):
    samples, stop = [], threading.Event()
    state = {}                      # per-trial machine-state record

    def sampler():
        state["start"] = cb.capture_state()
        while not stop.is_set():
            p, c = cb.read_counters()
            samples.append((time.monotonic(), p, c))
            stop.wait(0.25)
        state["end"] = cb.capture_state()

    th = threading.Thread(target=sampler, daemon=True)
    th.start()
    time.sleep(BASE_S)
    t_start = time.monotonic()
    dims, wall = burst(url, model_api, groups)
    t_req_end = time.monotonic() - t_start
    time.sleep(TAIL_S)
    stop.set()
    th.join()
    samples.sort(key=lambda x: x[0])
    idle_w = cb.baseline_idle_w(samples, t_start)
    metrics = cb.trim_and_energy(samples, t_start, t_req_end, idle_w)
    metrics.update({"dims": dims, "wall_s": round(wall, 3),
                    "t_req_end_s": round(t_req_end, 1),
                    "plane_mJ": metrics.pop("pkg_mJ"),
                    "state": state})
    return metrics


def cosine(a, b):
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return None
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


def mean_cosine(ref, other):
    """Mean over docs of cosine(ref_doc, other_doc)."""
    cs = [cosine(r, o) for r, o in zip(ref, other)]
    if any(c is None for c in cs):
        return None, cs
    return statistics.mean(cs), cs


def capture_spot(url, model, docs):
    vecs = []
    for d in docs:                       # batch-1, outside energy trials
        data, _ = embed_once(url, model, [d])
        vecs.append(data["data"][0]["embedding"])
    return vecs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=sorted(BACKENDS), required=True)
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--batches", type=int, nargs="+", default=BATCHES)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--spot", action="store_true",
                    help="capture the 10-doc embedding set only "
                         "(no energy trials)")
    ap.add_argument("--cosine-check", action="store_true",
                    help="offline: compare saved sets vs CPU reference")
    args = ap.parse_args()
    be = BACKENDS[args.backend]
    rdir = pathlib.Path(args.run_dir)
    rdir.mkdir(parents=True, exist_ok=True)

    if args.cosine_check:
        ref = json.loads((rdir / "embeddings-cpu.json").read_text())
        out = {}
        for name in ("igpu", "npu"):
            f = rdir / f"embeddings-{name}.json"
            if not f.exists():
                out[name] = "no capture"
                continue
            m, cs = mean_cosine(ref["vectors"],
                                json.loads(f.read_text())["vectors"])
            out[name] = {"mean_cosine": round(m, 5),
                         "per_doc": [round(c, 5) for c in cs],
                         "gate": "PASS" if m >= 0.99 else "FAIL",
                         "gate_threshold": 0.99}
        print(json.dumps(out, indent=1))
        return

    docs = load_docs()

    if args.spot:
        vecs = capture_spot(be["url"], be.get("model_api"), docs)
        dims = {len(v) for v in vecs}
        assert len(dims) == 1, f"mixed dims {dims}"
        (rdir / f"embeddings-{args.backend}.json").write_text(json.dumps(
            {"backend": args.backend, "dim": dims.pop(),
             "docs_sha": [f"transcript-{i:02d}" for i in
                          range(1, N_DOCS + 1)],
             "vectors": vecs}, indent=0))
        print(f"spot capture: {args.backend} dim={len(vecs[0])}")
        return

    results = {"backend": args.backend, "plane": be["plane"],
               "model": be["model"], "gguf_sha256": GGUF_SHA256,
               "llama_cpp": ("1.1.1-dev build 12977 commit 1579b02545"
                             if args.backend != "npu" else "FLM "
                             "(2026.50.7; quant not exposed)"),
               "flags": ("FLM server-side (not exposed)"
                         if args.backend == "npu" else
                         "--embeddings -c 2048 -b 2048 -ub 2048 "
                         "--parallel 1" +
                         (" -ngl 99" if args.backend == "igpu" else "")),
               "trials": 1 + args.trials, "cells": []}
    for batch in args.batches:
        # partition returns index groups; requests carry the doc text
        groups = [[docs[i] for i in g]
                  for g in partition(N_DOCS, batch)]
        cells = []
        # warmup trial 0: run + discarded BEFORE measurement, always
        w = (npu_trial if args.backend == "npu" else rapl_trial)(
            be["url"], be["model_api"], groups)
        print(f"batch {batch}: warmup trial 0 complete "
              f"(discarded; wall {w['wall_s']} s)")
        for trial in range(1, args.trials + 1):
            try:
                m = (npu_trial if args.backend == "npu"
                     else rapl_trial)(be["url"], be["model_api"], groups)
            except Exception as e:              # noqa: BLE001
                cells.append({"trial": trial, "batch": batch,
                              "status": f"failed: {e}"})
                print(f"batch {batch} trial {trial}: FAILED ({e})")
                continue
            m.update({"trial": trial, "batch": batch})
            ok = (all(isinstance(d, list)
                      for d in m["dims"])
                  and m["plane_mJ"] is not None)
            m["ok"] = ok
            cells.append(m)
            e_doc = (m["plane_mJ"] / N_DOCS if ok else None)
            print(f"batch {batch} trial {trial}: "
                  f"{m['plane_mJ']:.0f} mJ ({e_doc:.1f} mJ/doc), "
                  f"docs/s {N_DOCS / m['t_req_end_s']:.1f}, wall "
                  f"{m['t_req_end_s']} s"
                  if ok else f"batch {batch} trial {trial}: INVALID "
                             f"(dims={m['dims']}) — recorded")
        results["cells"].append({"batch": batch, "trials": cells})
        time.sleep(GAP_S)
    (rdir / f"embed-{args.backend}.json").write_text(
        json.dumps(results, indent=1))
    print(f"wrote {rdir / f'embed-{args.backend}.json'}")


if __name__ == "__main__":
    main()
