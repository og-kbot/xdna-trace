# XDNA2 tooling landscape — survey of 2026-12-29

Scope: existing products for AMD Ryzen AI (XDNA/XDNA2) NPU tooling on
Linux — monitors, validation/enablement, profilers, energy measurement,
benchmarks, runtimes. Produced by the corrected survey protocol after
two search misses (boxwrench/xdna-top, lhl/amdtop) were caught by the
operator. This file is the survey of record; MON-1 in docs/BACKLOG.md
cites it rather than duplicating it.

## Method (and query log, including nulls)

GitHub API repository search, sorted by stars, per_page 10–15 per
family; then README-level reads on lane-threatening hits; then two web
lanes (Exa research-intent, category phrasing). Nulls and low-value
hits are logged to bound coverage honestly.

| # | Query (GitHub, sort=stars) | New finds |
|---|---|---|
| Q1 | `npu monitor amd` | siltide, xdna-stat's kin (mission-center fork, rymon, Glanz, tri-mon) |
| Q2 | `ryzen ai npu` | lemonade/FLM scale, napkin, artlite, LIRA, nix flakes |
| Q3 | `xdna` | amd/Triton-XDNA, open-xdna, xdna-ng |
| Q4 | `amdxdna` | xdna-stat, xdna-npu-toolkit, ryzen-ai-arch, strix-enabler, xdnaioctl |
| Q5 | `npu profiler linux` | mostly noise (Ascend/vLLM profilers); unified-ai-profiler surfaced via web lane instead |
| Q6 | `topic:xdna` | npuhalo, npurun, whisper-xdna, npu-screen-recall, amd-npu-stable-diffusion |
| Q7 | `topic:amd-npu` | npukit-adjacent apps, decky-NNSR, phoenix-npu-pqc, FastFlowLM COPR |
| Q8 | `amdgpu_top` | Umio-Yasuno/amdgpu_top 1785★ (foundation lib), packaging fleet |
| Q9 | `npu energy measurement` | npu-watt, hx370_operator_energy, npu-whisper, DynamisBench, own repo |
| Q10 | `ollama amdnpu` | mlxtop 172★, Ollama-For-AMD-Installer 385★, strix-halo-guide 394★ |
| W1 | Exa web: "AMD XDNA NPU Linux tool monitoring profiling tracing benchmark energy 2026" | xdna-stat detail, xrt-smi 1.9 docs, xdna-npu-toolkit, PjSalty/linux-ryzen-ai-npu, jac-76/npu-whisper, npukit |

Known-coverage gaps (not searched this pass): SearXNG/Brave/Tavily as
separate lanes (W1 ran Exa only); Reddit/HN-only projects; Windows-only
tools beyond what leaked in; Chinese-language ecosystem; GitLab/Codeberg.

## Landscape by category

### 1. Live monitors (TUI/GUI)

| Tool | Stars | Lang | Last push | NPU signal | Notes |
|---|---|---|---|---|---|
| lhl/amdtop | 112 | Rust | 2026-07-23 | DRM fdinfo `drm-engine-*` | nvitop-style, crates.io + AUR; maintainer quiet, 4 PRs unanswered; issue #9: in-tree driver shows 0% util |
| boxwrench/xdna-top | 41 | Python | 2026-10-18 | ioctl + sysfs | NPU+iGPU unified, CI, release discipline |
| maximpri/mlxtop | 172 | ? | 2026-12-28 | per-server | "See why your local LLM is slow" — top for Ollama/llama.cpp/vLLM/LM Studio; LLM-aware, closest conceptual cousin to our question |
| moezdil/siltide | 38 | Go | 2026-12-28 (active) | vendor plugins (HAMi list) | 15-vendor fleet monitor; AMD validated on RDNA4 dGPU, XDNA fixture-level; JSON/Prometheus fleets |
| michael-greider/xdna-stat | 1 | C | 2026-08-07 | direct DRM ioctls @10Hz + **firmware RTOS telemetry** | built ON Ryzen AI 7 350 (Krackan, NPU6) — our silicon; hw contexts, per-PID BO memory, RTOS schedules/syscalls/DTLB misses/preemptions, full SMU gpu_metrics decode, UMA carveout config |
| mcolsen/nputop | 5 | Python | 2026-09-05 | sensor ioctl | dormant; quality PR closed unmerged |
| szoran53/mission-center-npu, jensjohansen/ryzen_monitoring, Pranav-P-S/Glanz, Peterc3-dev/tri-mon | 0 each | various | 2026 | various | small/early GUI/CLI monitors |

### 2. Vendor/official tooling

- **`xrt-smi`** (Ryzen AI SW 1.9.0, AMD official): `examine` (platform,
  power, AIE partitions), `validate` (latency/throughput/GEMM-TOPS),
  `configure --pmode`. Power reporting STX+ only, Linux "estimated
  power unavailable". NOT installed on our host (part of XRT stack).
  **This partially invalidates "no nvidia-smi equivalent exists"** —
  an official vendor CLI exists; our host just never had the XRT
  userland. The gap is narrower than claimed: per-request causality,
  energy attribution, and trace capture remain uncovered.
- `amd/RyzenAI-SW` ships an ONNX performance/power benchmark script.

### 3. Validation / enablement

- **tibrezus/xdna-npu-toolkit** (7★, active 2026-12-27): `doctor`-style
  detection + stack validation + feasibility verdict, memlock and
  power-mode fixes, XDNA1 VitisAI-EP probes. **Overlaps xdna-trace's
  doctor in spirit** — theirs is enablement-first, ours is
  capture-readiness. Prior art to cite, not to duplicate.
- julianmb/npuhalo (NPU+iGPU live verification), craigchandler/
  ryzen-ai-arch (in-tree driver on Arch — directly relevant to our
  host), denys-fedorchenko/amd-npu-strix-enabler (aie2p enabler for
  Strix Point/Krackan — our silicon class), nix flakes (robcohen,
  noamsto), alessandrolattao/FastFlowLM COPR.

### 4. Profiling / energy measurement (our lane)

- **xdna-trace (this repo)** — unique among the field in:
  tracepoint-level job/fence brackets (µs), request↔job correlation
  via Lemonade journal, mJ/request and J/token with power sidecar,
  pre-registered verdicts, Perfetto export, capture integrity.
- **michael-greider/xdna-stat** is the closest *counter-side*
  competitor: firmware RTOS telemetry (schedules, preemptions, DTLB
  misses, DMA) answers some "where does time go" questions from live
  counters rather than traces. Must be read before any claim that
  "nobody can show why slow."
- hetero-ai-profiler/unified-ai-profiler (8★, Korean): normalized
  cross-accelerator JSON schema (duration/TTFT/TPOT/power/memory on
  one timeline). Schema standardization, not kernel tracing.
- jac-76/npu-whisper: reproducible RAPL-energy whisper benchmarking
  (~45 J/transcription NPU vs ~400 J CPU). PjSalty/linux-ryzen-ai-npu:
  ONNX-on-NPU via rootless container with J/image vs CPU/iGPU on the
  same chip. linkyyyyy/hx370_operator_energy: idle-subtracted
  per-operator energy (HX370). hotschmoe/npu-watt: per-rail J/token
  (Snapdragon). **Energy-per-X claims are now common practice;**
  our differentiators are causality (tracepoints) and correlation,
  not energy measurement per se.
- Tjabooo/npukit: `npu bench` (tok/s, TTFT, package power), waybar
  integration — desktop-integration prior art.

### 5. Runtimes / compute (context, not competitors)

FLM 2251★, lemonade 6544★, mlir-aie 731★, IRON 165★, Triton-XDNA 64★,
napkin 47★ (native Strix Halo engine), artlite 45★, open-xdna 48★
(XDNA1 bring-up; measured NPU ~6× slower than 780M at dense GEMM),
ggml-xdna1 (GGML backend for XDNA1), npurun (ternary GGUF), LIRA (ASR),
plus the app tier (whisper-xdna, cosyvoice, stable-diffusion,
screen-recall, PQC, super-resolution).

## Corrections to prior session claims

1. "No nvidia-smi equivalent exists" → **wrong at vendor level**
   (xrt-smi exists; absent from our host because XRT userland was
   never installed). The instrument gap is narrower: request-level
   causality, energy attribution, trace capture.
2. "The visibility lane is three monitors" → **five-plus** (add
   siltide, xdna-stat, mlxtop; plus small GUI forks).
3. "Nobody does energy measurement" → **wrong**: J/token and per-
   operator energy are established practice (npu-whisper,
   hx370_operator_energy, npu-watt, PjSalty). Our unique ground is
   trace-level causality + request correlation + protocol discipline.
4. xdna-stat (built on our exact silicon, with firmware RTOS
   telemetry) must be evaluated hands-on before any "our instrument
   is unique" wording.

## Implications for MON-1 / R3

- Monitor-lane contribution (option a): even weaker than before —
  four incumbents plus an official vendor CLI.
- Substrate (option b): still coherent, but its "nobody has this"
  pitch must be retested against xdna-stat's ioctl telemetry.
- R3 (two-stack) unchanged as lead, and strengthened: the ecosystem
  evidence base (strix-halo-guide 394★, Ollama-For-AMD-Installer
  385★) shows the audience is real.
- Second pass owed per protocol: SearXNG/Brave/Tavily as distinct
  lanes; Chinese-language ecosystem; r/A LocalLLaMA-only projects.
