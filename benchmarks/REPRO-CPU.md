# Reproducing the CPU-vs-NPU energy comparison

Five steps, one session, ~30 minutes of wall time. This is the guide
for benchmarks/PROTOCOL-COMPARISON.md — read that first for the
protocol's honesty rules (±10% target, equivalence gate, no post-hoc
trial rejection, asymmetric planes). Every command below was run on
the reference host (AMD Ryzen AI 7 PRO 350, Arch, kernel 7.3.7);
adjust paths, not semantics.

## Step 1 — Verify a CPU power counter exists on your host

```bash
cat /sys/class/powercap/intel-rapl:0/name              # expect "package-0"
cat /sys/class/powercap/intel-rapl:0/max_energy_range_uj
```

`intel_rapl` binds to AMD Zen (Fam 17h+) as well as Intel — "Intel
RAPL on an AMD box" is expected. If `energy_uj` is missing, STOP:
this protocol's honest outcome on such a host is "E_cpu_per_task not
measurable," not a substitution. Sanity-check granularity by reading
`energy_uj` twice ~1 s apart while idle: the delta should be small
and positive (reference host: ~0.13 J/update, ~4 W idle → ~4 J/s).

## Step 2 — Install llama.cpp and pin the exact runtime

```bash
pacman -S llama-cpp            # or build from a tagged source; RECORD it
llama-server --version         # record: version + build commit
```

Download the model and record its hash — the pinned quant is
Q4_K_M; if you benchmark a different model, re-pin and re-record:

```bash
curl -L -o gemma-3-1b-it-Q4_K_M.gguf \
  https://huggingface.co/ggml-org/gemma-3-1b-it-GGUF/resolve/main/gemma-3-1b-it-Q4_K_M.gguf
sha256sum gemma-3-1b-it-Q4_K_M.gguf   # record
```

Start the server with pinned flags (record `nproc` output too):

```bash
llama-server -m gemma-3-1b-it-Q4_K_M.gguf -t "$(nproc)" \
  --parallel 1 -c 8192 --port 13306 --temp 0.0 &
```

Greedy decoding (`--temp 0.0`) is required — it makes trials
repeatable and is what lets the equivalence gate detect divergence.

## Step 3 — Assemble the corpus

The comparison task is "summarize meeting transcripts": 10 prompt
payloads, `stream: true`, `stream_options.include_usage: true`,
`max_tokens: 128`, greedy. On the reference host the corpus lives
OUTSIDE this repo, in the campaign tree, at the ABSOLUTE path
`~/labs/projects/npu-campaign/tasks/demo-fresh-eyes/scratch/run2/payloads/`
(clearly labeled synthetic, seed 20261210); the pinned model file
lives at `~/models/gguf/gemma-3-1b-it-Q4_K_M.gguf` (sha256
8ccc5cd1...135 — verify before launch). For your own corpus: same
shape, same max_tokens, and it must be the SAME corpus you fed the
NPU side — the equivalence gate is meaningless otherwise.

### RAPL read access (do this before the first run)

`energy_uj` and `max_energy_range_uj` are root-readable (0400) by
default; the harness needs unprivileged read access:

    # one-session fix:
    sudo chmod a+r /sys/class/powercap/intel-rapl:0/{energy_uj,max_energy_range_uj}
    # persistent fix (survives reboot) - udev rule:
    echo 'ACTION=="add", SUBSYSTEM="powercap", KERNEL=="intel-rapl:0", RUN+="/bin/chmod a+r energy_uj max_energy_range_uj"' \
      | sudo tee /etc/udev/rules.d/99-rapl-read.rules

(The reference runs used the one-session chmod; note that sysfs
permissions reset at reboot unless the udev rule is installed.)

## Step 4 — Run: bracketing + warmup + trials

```bash
.venv/bin/python benchmarks/cpu_baseline.py \
  --trials 3 --threads "$(nproc)" \
  --payload-dir <payloads> --sse-dir <outdir>
```

The script handles the protocol's measurement discipline for you:
background-load control (baseline window immediately before each
trial), package-0 bracketing with wrap-aware deltas, one continuous
sampler per trial, warmup trial 0 (run + discarded, always), trim of
boundary (b) only after the request phase ends, per-request output
token counts from the usage chunks. ~12 minutes wall time. It writes
`cpu_baseline.json` plus raw per-trial samples — keep the samples.

## Step 5 — Read the results through the gates

`cpu_baseline.json` → per-trial `pkg_mJ`, `tokens`, `t_req_end_s`:

1. **Equivalence gate**: compare each trial's batch output-token sum
   against the NPU side's. >10% difference → the run is NOT
   comparable; report it as such, do not average it in.
2. **All trials count**: median over the measured trials. Discarding
   a trial after seeing its data violates the protocol. The warmup
   trial is your protection against wanting to.
3. **Report both numbers**: energy-per-task (fleet-formula input:
   batch pkg_mJ ÷ 10 ÷ 1000) and energy-per-token (survives small
   output divergence).
4. **State the plane on every figure**: CPU = RAPL package-0
   (includes SoC/RAM); NPU = amdxdna driver power (excludes CPU
   orchestration). A figure without its plane label is not a result.

Reference outcome (2026-12-12, for calibration — yours will differ
with hardware/model): CPU median 61.1 J/task, 581 mJ/tok vs NPU
7.6 J/task frozen-boundary → 8.0x (benchmarks/RESULTS.md).

## iGPU (Vulkan) column — differences from the CPU path

The iGPU harness (benchmarks/igpu_baseline.py, protocol amendment
v0.9.0) follows the same discipline with these differences:

- Server: the Vulkan build of llama.cpp at the pinned source
  commit (reference host: ~/labs/projects/llama-vulkan-build,
  binary at build/bin/llama-server; upstream v1.1.1 ships no
  Linux binaries and the AUR vulkan package conflicts with the
  pinned CPU-only one). Port 13307.
- Flags: -ngl 99 (all layers on GPU) and NO -t flag — the GPU
  path is not thread-pinned (the recorded run let it default;
  n_threads=8 appears in the server log). Do not copy the CPU
  template's -t "$(nproc)".
- Verifying device assignment: the ggml init log prints the
  "all layers assigned to Vulkan0" line only at verbosity 10.
  At default verbosity, verify offload behaviorally instead
  (decode tok/s well above CPU, TTFT ~0.04 s) and/or via
  vulkaninfo device match.
- Output convention: runs write under benchmarks/runs/igpu-<date>/
  (gitignored). Warmup trial 0 runs even for a single measured
  trial — budget ~50 s for it.
- Smoke sanity anchor: the correct reference is the recorded
  artifacts (105 tok/task, ~2.8 s/request end-to-end on CPU),
  not any figure in older drafts of this guide.

## Corpus table (which corpus belongs to which column)

There are exactly two corpora. They are different files; do not
mix them.

| Column | Corpus | Location |
|---|---|---|
| Chat/summarization (cpu_baseline.py, igpu_baseline.py) | 10 prompt payloads (JSON, seed 20261210) | `~/labs/projects/npu-campaign/tasks/demo-fresh-eyes/scratch/run2/payloads/` (external, absolute) |
| Embeddings (embed_baseline.py, amendment v0.9.1) | 10 meeting transcripts (plain text) | `benchmarks/demo-data/transcript-*.txt` (in-repo) |

The embeddings amendment calls demo-data "the exact
summarization-payload corpus" — that phrasing is wrong: demo-data
are the raw transcripts; the chat payloads are prompt-wrapped JSON
derived from them. Same source material, different files, both
pinned; a reproduction must use the column's own corpus.

Model files (absolute, reference host):
- Chat: `~/models/gguf/gemma-3-1b-it-Q4_K_M.gguf` (sha256
  8ccc5cd1...135)
- Embeddings: `~/models/gguf/embeddinggemma-300M-Q8_0.gguf`
  (sha256 b5ce9d77...90d63) — this repo ships only Q8_0, so the
  CPU/iGPU embeddings quant was forced, not chosen.

## Reproducing the embeddings column

    ~/labs/projects/xdna-trace/benchmarks/embed-servers.sh cpu   # starts the pinned CPU embeddings server
    .venv/bin/python benchmarks/embed_baseline.py --backend cpu \
        --trials 3 --run-dir benchmarks/runs/embed-repro-<date>

`embed_baseline.py` flags: `--run-dir` (REQUIRED — output dir,
gitignored, convention `embed-<date>` or `state-<desc>-<date>`),
`--backend {npu,cpu,igpu}`,
The state-capture implementation lives in `cpu_baseline.py`
(`capture_state`); all three baselines import it. Pin check:
`llama-server --version` must read `1.1.1-dev build 12977,
commit 1579b02545` (see PROTOCOL-COMPARISON.md pins).
`--batches {1,4,8}`, `--trials N` (1 warmup + N measured per
cell; `--trials 1` is supported for spot reproductions but the
protocol's reported numbers are always median over >=3 measured
trials — compare a repro median against the recorded median, not
one trial against a median). Output: `benchmarks/runs/embed-<date>/`
(gitignored). The single-trial fresh-eyes window convention (~+/-15%
around the recorded median) is a task-level allowance, not a
protocol number.

**CPU frequency/thermal state (harness-native, WO-2)**: no manual
capture is needed. Each trial now records a `state` object in the
run JSON (trial start + end): per-CPU MHz from /proc/cpuinfo, the
k10temp Tctl reading, and the cpu0 scaling governor. The samples are
taken by the existing sampler thread's tick — no new threads, no
capture script. On hosts without k10temp the Tctl field is `null`
(recorded degradation, not a failure). The convention stands: state
data ships with every run, because package energy depends on boost
and thermal state — a repro that lands far off the recorded median
with matching wall time can be checked against the shipped `state`
record and turned from a mystery into a characterized effect.

## Honesty rules this guide inherits

No post-hoc trial rejection (warmup handles cold start). Failures
and invalid runs are recorded, not retried into compliance. "Not
measurable on this host at ±10%" is a valid conclusion — the honest
negative is a deliverable, not an embarrassment.
