#!/usr/bin/env python3
"""pm_stress.py — attempt active reproduction of the amdxdna PM-resume /
hwctx-restart bug family (amd/xdna-driver #1566, #1766/#1780).

Failure signature targeted:
  - NPU runtime-suspends after ~5s idle (driver autosuspend).
  - Bug fires when a client *exits* while the NPU is suspended or transitioning
    (context destroy during suspend), or when a context must *restart* across a
    resume while other clients churn (#1566: lookup of a freed CU BO, ~1% rate).
  - Silent variant: mailbox channel goes dead without DRM errors (#1766 family).

Strategy: many short-lived concurrent inference clients against lemond, with
idle gaps sized to force autosuspend between rounds, killing clients
mid-stream so contexts are torn down at the worst moments. Run under
`xdna-trace record` so any anomaly yields a Perfetto artifact.

Run (root required only if launching under trace capture):
    ./pm_stress.py --rounds 40 --clients 4 --idle 7
Watch the journal afterwards:
    journalctl -k -g 'amdxdna|mbox|xdna' --since -10min
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request

LEMOND = "http://127.0.0.1:13305/api/v1/chat/completions"

PROMPTS = [
    "Summarize the causes of the French Revolution in 3 paragraphs.",
    "Write a Python function that flattens nested dicts, with docstring.",
    "Explain zram vs disk swap trade-offs on a laptop. Be concrete.",
    "Draft a polite bug report for a driver that hangs under load.",
]


def models() -> list[str]:
    try:
        with urllib.request.urlopen("http://127.0.0.1:13305/api/v1/models", timeout=5) as r:
            data = json.load(r)
        return [m["id"] for m in data.get("data", data if isinstance(data, list) else [])]
    except Exception:
        return []


def one_request(model: str, prompt: str, kill_after: float | None) -> str:
    """Stream one chat completion; optionally abort mid-stream (client exit
    while NPU jobs are in flight / device suspending — the #1566 window)."""
    payload = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": True,
        "max_tokens": 128,
    }).encode()
    req = urllib.request.Request(
        LEMOND, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            chunks = 0
            for _ in resp:
                chunks += 1
                if kill_after and chunks * 0.05 >= kill_after:
                    # Hard abort: close socket mid-generation.
                    resp.close()
                    return f"aborted@{chunks}"
        return f"done({chunks} chunks)"
    except Exception as e:  # noqa: BLE001 — the failure mode IS the data
        return f"error:{type(e).__name__}:{e}"


def round_run(model: str, clients: int, kill_frac: float) -> list[str]:
    prompts = [PROMPTS[i % len(PROMPTS)] for i in range(clients)]
    kills = [
        1.0 + 0.5 * i if (i / max(clients - 1, 1)) < kill_frac else None
        for i in range(clients)
    ]
    with cf.ThreadPoolExecutor(max_workers=clients) as ex:
        futs = [ex.submit(one_request, model, p, k) for p, k in zip(prompts, kills)]
        return [f.result() for f in futs]


def journal_errors(since: str = "-5min") -> str:
    out = subprocess.run(
        ["journalctl", "-k", "--since", since,
         "--grep", "amdxdna|mbox|xdna| Hung | hung ", "--no-pager", "-q"],
        capture_output=True, text=True)
    return out.stdout.strip()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--rounds", type=int, default=40)
    ap.add_argument("--clients", type=int, default=4)
    ap.add_argument("--idle", type=float, default=7.0,
                    help="idle gap between rounds; >5s forces autosuspend")
    ap.add_argument("--kill-frac", type=float, default=0.5,
                    help="fraction of clients aborted mid-stream each round")
    ap.add_argument("--model", default=None)
    ap.add_argument("--fail-fast", action="store_true",
                    help="stop on first kernel-side amdxdna error")
    args = ap.parse_args()

    avail = models()
    model = args.model or (avail[0] if avail else None)
    if not model:
        sys.exit("no model loaded in lemond; load one first (e.g. gemma3-1b-FLM)")
    print(f"model: {model}  rounds={args.rounds} clients={args.clients} "
          f"idle={args.idle}s kill-frac={args.kill_frac}", flush=True)

    anomalies = 0
    for rnd in range(1, args.rounds + 1):
        t0 = time.monotonic()
        try:
            results = round_run(model, args.clients, args.kill_frac)
        except KeyboardInterrupt:
            print("interrupted", flush=True)
            return 130
        dt = time.monotonic() - t0
        errs = journal_errors(since="-1min")
        flagged = "OK"
        if errs:
            anomalies += 1
            flagged = "!! KERNEL ANOMALY"
            print(f"--- round {rnd}: {errs[:2000]}", flush=True)
        print(f"round {rnd:3d}: {dt:6.1f}s  {'; '.join(results)}  {flagged}",
              flush=True)
        if errs and args.fail_fast:
            return 2
        time.sleep(args.idle)  # >5s: driver autosuspend engages between rounds

    print(f"\n{args.rounds} rounds complete, {anomalies} kernel anomalies")
    return 1 if anomalies else 0


if __name__ == "__main__":
    main()
