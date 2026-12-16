# Case study: mail-attachment OCR — CPU (tesseract) vs NPU (MiniCPM-OCR)

Real-world comparison from the operator's mail-agent project
(2026-12-15), measured with xdna-trace v0.6+ power sampling and the
kernel RAPL interface. Committed here as a documented workload for the
tool; the operator decides whether it ships publicly.

## Workload

Two image-only scanned PDFs (200 DPI renders of typed text — one English
business note, one Spanish legal-style notice), each OCR'd to text.
Full methodology, corpus, and ground-truth text live in the mail-agent
repo: `pii-gateway/ocr-corpus/` and `pii-gateway/ocr_spike.py`.

## Measurements

| Metric (both docs) | CPU tesseract 5.5.5 | NPU MiniCPM-OCR-1.0 (FLM v1.0.14) |
|---|---|---|
| Wall time | 1.23 s | 15.82 s (7.55 + 8.27) |
| Mean CER | 0.31 % | 0.19 % |
| Energy | 21.86 J CPU package (RAPL delta, incl. ~3.6 J idle) | ~17 J NPU domain (xdna-trace, 250 ms sampling, incl. idle tail) |
| Power character | ~18 W active package, 16-thread burst, 1.2 s | 556 mW avg / 1147 mW peak over a 30.6 s capture |

xdna-trace artifacts: 16,800 trace events, 1,400 NPU job bars, per-request
power integration from `power.jsonl` (`~/.local/state` sidecar of the run:
avg 556 mW, peak 1147 mW).

## The interesting part: per-document energy

The headline "energy wash" hides a real difference. Normalizing per
document and subtracting idle baselines:

- CPU: ~18.2 J active → **~10.9 J/document**
- NPU: ~9.2 J active → **~4.6 J/document**

**The NPU used ~2.4× less energy per document.** The integrated-window
comparison initially read as a wash because the NPU capture included idle
tail time.

## Why the NPU still lost the decision

1. **Wall time: 12.9× slower** (15.8 s vs 1.23 s for both documents).
   MiniCPM-OCR's vision prefill (~2,600 tokens, ~7 s TTFT) dominates on
   single-page documents; tesseract's recognition pass is milliseconds.
2. **Batched throughput untested.** Tesseract parallelizes across cores
   (multiple documents at once); a single NPU stream serializes. Whether
   the NPU's per-document energy advantage survives a throughput race —
   documents/joule amortized over batches, larger multi-page documents
   amortizing one prefill — is the open follow-up benchmark.
3. **Quality was a wash** (0.19 % vs 0.31 % CER on clean typed text), so
   accuracy could not tip the scale. On handwriting or photos — where
   tesseract fails — accuracy would dominate and the calculus changes.

## Decision

CPU tesseract stayed as the OCR engine. NPU integration deferred with
documented reconsideration triggers (batched/multi-page workloads,
hard-content documents, faster vision prefill in future FLM releases).

## Takeaway for xdna-trace

This is the workload class the tool was built to adjudicate: short-burst
NPU jobs whose energy story is invisible without 250 ms sensor sampling
and per-request integration. The caveat this case study adds to the
tool's methodology docs: **compare per-document (or per-request) energy
with idle baselines subtracted — an integrated capture window that
includes idle tail will systematically flatter the low-power engine on
wall-time-lopsided workloads.**
