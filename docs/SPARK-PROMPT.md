# Spark strategist test — run instructions

Purpose: compare **Muse Ember 1.1 (OpenCode Go, free)** vs
**Muse Spark 1.3 (OpenRouter, `meta/muse-spark-1.3`, $1.25/$4.25 per 1M)**
on the same architect brief, graded on a fixed rubric. If the frontier
tier doesn't beat the worker tier, the tier isn't justified for this
work — record that honestly.

## 1. Build the packet

```bash
cd ~/labs/projects/xdna-trace
python3 scripts/build_spark_packet.py   # writes docs/SPARK-PACKET.md
```

Regenerable; gitignored. Expect ~50k tokens (~$0.10/run).

## 2. Set up Spark on OpenRouter

Model ID: `meta/muse-spark-1.3` (1M context, verified live 2026-12-20).

In OpenCode (`opencode.jsonc`), add your OpenRouter key and select:

```jsonc
{ "model": "openrouter/meta/muse-spark-1.3" }
```

Or one-off via curl:

```bash
curl https://openrouter.ai/api/v1/chat/completions \
  -H "Authorization: Bearer $OPENROUTER_API_KEY" \
  -d '{"model":"meta/muse-spark-1.3","messages":[{"role":"user","content":"<packet>"}]}'
```

## 3. The brief (paste with the packet)

> You are a senior software architect reviewing the xdna-trace
> profiler for the AMD XDNA NPU (Ryzen AI), with a sibling project,
> mail-agent, needing a local NPU safety sink. The packet contains
> the code, README, measured benchmark evidence, git history, and
> the project's VISION doc.
>
> Answer in priority order:
> 1. Design the experiment that proves or refutes the ~50 GB/s
>    weight-stream (bandwidth-bound decode) estimate. What varies,
>    what is measured, what falsifies it?
> 2. Audit the evidential chain: is bandwidth-bound airtight from
>    current data, or is there a competing explanation the traces
>    haven't excluded?
> 3. Given the ceiling, architect the batch-first T4 reference case:
>    which tasks, what batching shape, what quality gates?
> 4. Roadmap: which next xdna-trace capability most unlocks an
>    upstream FOSS contribution?
>
> Constraints: no host-side decode optimization (physics closed
> that door — do not propose it); every claim must be trace-backed
> or labeled a hypothesis; PUBLIC/SYNTHETIC context only.

## 4. Run both, grade both

Run the identical brief + packet through Ember (Go) and Spark
(OpenRouter). Grade each answer on the rubric from `docs/VISION.md`:

- (a) correctly identifies the bandwidth ceiling
- (b) proposes something upstream-actionable
- (c) fits the T4 lane (batch/prefill-bound, not interactive decode)

Record the verdict in the git history (commit the graded outputs
under `docs/SPARK-PACKET/` or as a decision note). Budget: ~$0.10
per Spark run; five runs ≈ $0.50.
