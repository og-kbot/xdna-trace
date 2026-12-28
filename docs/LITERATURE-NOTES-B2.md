# Literature notes — model-comparison arm B (muse-ember-1.1, blind)

Method: independent single-paper extraction. Read only `README.md`,
`docs/FRAME-SPEC.md`, and the paper below; did not read
`docs/LITERATURE-NOTES.md`, `docs/BACKLOG.md`, or `docs/GAPS.md`.
Version read: arXiv 2606.23001v2 HTML full text
(https://arxiv.org/html/2606.23001v2), §§1–8, Tables 1–2, Figures 1–15.
Date: 2026-12-27. Every claim below cites a paper section/table/figure;
statements marked *Hypothesis* are this arm's inference, not the paper's.

## [W2-17-B] EnerInfer (arXiv 2606.23001) — status: read 2026-12-27

### Claims

- Decode has "configuration slack": lowering NPU and memory frequencies
  preserves QoE while improving energy efficiency (Abstract; §1, Fig. 1).
- The most energy-efficient NPU/DDR setting varies with model, engine,
  platform, and runtime, with no stable ranking across configurations
  (Abstract; §1 challenges C1–C2; §3 Observation 2, Fig. 5).
- EnerInfer predicts throughput/power for *unseen* LLMs from six structural
  hyperparameters across NPU/DDR settings (disaggregated random-forest
  models, §4.2–4.3), selects the most efficient QoE-satisfying setting from
  a Pareto frontier with online feedback (§4.5), and switches to an
  MPC-based thermal controller near the shell-temperature threshold (§4.4).
- Headline (Abstract): energy efficiency improves "up to 65%, 12%, and 24%
  on phones, a laptop, and a development board, respectively, without QoE
  violation"; §1 restates 9–65% efficiency gain and up to 11% *overall
  device* energy reduction vs default OS governors.

### Facts (cite sections/tables/figures)

- **What is scaled — both.** The decision space is the joint grid of NPU
  frequency levels `N_x` and memory (DDR) frequency levels `M_x`, `x=0` =
  lowest available level (§3, Fig. 5 caption). Prefill always runs at
  maximum NPU+Mem frequency to minimize TTFT; only **decode** is scaled
  (§3 para 1; §4.5 Algorithm 2 lines 2–3; §5 para 1). Energy accounting is
  restricted to components active in decode, i.e. NPU+Mem (§3 para 1).
- **How it is controlled — Linux path plus direct NPU set.** A custom
  memory-frequency governor accepts votes "via sysfs", modeled on Linux
  PM QoS; EnerInfer votes a *minimum* memory frequency (like cpufreq
  `scaling_min_freq`) and the governor takes the max over voters (§5
  para 2). The NPU frequency is "directly set", on the stated grounds that
  the NPU is exclusively used for inference (§5 para 2). No vendor-
  proprietary API is described; no driver (amdxdna or other) is named.
- **Engines.** In-house Ollama-like serving framework on phones + laptop;
  RKLLM on the Orange Pi 5 Pro board (§5 para 1). A GPU variant (MLC-LLM/
  OpenCL on Mali-G610, same board) is reported as an extension in §4.6 fn 2.
- **Platforms.** High-end phone (H-phone), mid-tier phone (M-phone),
  "a laptop", and Orange Pi 5 Pro development board (§§3, 6). **No XDNA2,
  AMD, or Ryzen result appears anywhere in v2** (full-text check 2026-12-27),
  and the laptop's SoC/NPU is never named. The board is Rockchip/RKLLM-based
  (§5). *Hypothesis:* the laptop NPU is whatever the in-house framework
  targeted, but the paper gives no model, clock values, or vendor.
- **No absolute frequencies disclosed.** v2 contains no MHz/GHz values and
  no GB/s bandwidth figures (full-text probe for "MHz": no match); settings
  exist only as ordinal levels M0…/N0… in figures (Figs. 4–8).
- **Power measurement.** Phones/laptop: in-house ADC monitor sampling
  voltage drop across a per-component current-limiting resistor (§6
  "Platforms"). Board: external FNIRSI meter on total system power, minus
  idle (§6). The paper stresses commercial devices "lack hardware support
  for measuring component-level (e.g., NPU) power consumption" (§1, C1).
- **Motivation premise.** "The decode phase is heavily
  memory-bandwidth-bound" and default governors pin NPU/Mem at maximum
  (§1, Fig. 1 discussion); decode is dominated by GEMV operators (§4.2).

### Numbers-with-conditions

- Fig. 1 scenario (text polishing, phone): an alternative frequency
  configuration cuts **NPU+Mem power by 44%** while keeping throughput
  **above 10 tok/s**, improving NPU+Mem efficiency (tok/J) by **38%** (§1).
  Per-component (NPU vs Mem) split of the 44% is shown only as figure bars,
  not stated in text.
- Fig. 4 (Qwen2-1.5B, phone, NPU+Mem efficiency): energy-optimal setting is
  **+70% efficiency** vs max-frequency; **−20% throughput → +40% efficiency**
  (§3 Observation 1).
- Fig. 7 (laptop, 300 synthetic models): throughput normalized to peak
  spreads **0.6–0.9 at setting M6N0** — model-dependent, not a single ratio
  (§3 Observation 2).
- Fig. 5 (phone, 300 models): best efficiency ranking is usually at low
  levels (e.g. M1N0) that miss QoE; from **M4–M8, lowering NPU frequency
  degrades both efficiency and throughput** (inferior region) (§3
  Observation 2).
- Fig. 8 (laptop): at fixed setting M6N3, combined NPU+Mem power spans
  **2.6–3.8 W across models** (§3 Observation 2).
- Table 2 (QoE = 5 or 10 tok/s; Default = max freqs; Deadline = minimal
  config just meeting QoE): EnerInfer(5 tok/s) efficiency vs Default —
  H-phone **+50–65%**, M-phone **+26–27%**, laptop **+10–15%**, board
  **+9–24%** (§6.2). Default speeds 8.8–33.4 tok/s fall to ≈5–12 tok/s at
  QoE-5 settings. Deadline can be *worse* than Default (laptop −12%/−16%
  at 5 tok/s). Some cells cannot reach 10 tok/s even at max ("–", Table 2).
- Predictions (§4.2–4.3, §6.1): throughput MAPE ≈2.3–4.2% (synthetic test),
  power MAPE 1.5–2.2%; on unseen real models average deviations 5.4–12%
  across platforms; Kendall's τ on efficiency ranking 0.90–0.96 (phones/
  laptop), 0.65 (board).
- Thermal (§3 Observation 3; §6.3): at peak freqs shell exceeds 42 °C in
  ~100 s, 45 °C in ~200 s. Back-to-back Qwen2.5-1.5B-Q4: Default generates
  690 tokens in 40 s to threshold; energy-aware sustains 165 s / 1784
  tokens; thermal-aware +27.9% tokens, +32.1% duration vs energy-only.
- End-to-end (§6.4, Fig. 15): whole-device energy saving only **4.2–11%**
  vs Default, because display/CPU/GPU draw power, decode is ~50% of task
  time (prefill ~3%), and display duration is fixed. QoE there is 10 tok/s.

### Gap-hunt answers

1. **DVFS mechanics.** Both NPU core clock *and* DDR/Mem clock are scaled,
   jointly, over discrete ordinal levels; prefill stays at max, decode is
   scaled (§3, §4.5, §5). Gains: NPU+Mem power −44% at >10 tok/s on the
   Fig. 1 phone scenario; component efficiency up to +65% (phones), with
   per-component split not quantified in text. On DDR frequency vs
   bandwidth: the paper never states the relation — no MHz, no GB/s, no
   BW-vs-level curve (§§3–6, Figs. 4–8 show only ordinal levels).
   *Hypothesis:* lowering DDR clock lowers peak/effective bandwidth
   (the floor moves down), and the efficiency win comes mainly from the
   superlinear power-vs-frequency/voltage curve (§2.2: higher frequency
   necessitates higher voltage, power scales quadratically) plus the fact
   that QoE targets (5–10 tok/s) sit far below peak throughput — not from
   saving power at constant bandwidth. The paper's own data are consistent
   with a moving floor: throughput does fall when levels drop (Figs. 4, 7),
   just not by a universal proportion.
2. **Platforms/control.** No XDNA2/AMD/Ryzen results; platforms are two
   phones, an unnamed laptop, and Orange Pi 5 Pro (RKLLM) (§§5–6). Control
   is the Linux path: sysfs PM-QoS-style voting for memory minimum
   frequency plus direct NPU frequency set (§5). NPU frequency control is
   otherwise "often either static or manually-controlled" and mobile NPUs
   mostly lack performance counters (§2.2).
3. **vs DRAM-bound-at-max-clocks (R_agg ≈ 1.0–1.3).** *Supports the premise
   qualitatively, neither confirms nor contradicts the ratio.* The paper
   asserts decode is memory-bandwidth-bound (§1) and GEMV-dominated (§4.2),
   but publishes no bandwidth floor, blob size, or absolute clocks, so an
   R_agg-style check is impossible from it. It does **not** show throughput
   falling proportionally to DDR level: Fig. 7 spread (0.6–0.9 at M6N0
   across models) and Table 2 (large tok/s headroom above QoE at Default,
   efficiency sometimes *improving* at much lower speed, sometimes
   worsening under Deadline) show a slack-dominated regime — max clocks
   overshoot any plausible QoE floor, so most of the observable effect is
   "still above floor, much less power", not a proportional BW law. The
   M4–M8 inferior region (Fig. 5) is the one place where cutting NPU clock
   at fixed Mem hurts both axes — consistent with crossing into a
   compute-limited corner, but the paper does not analyze it that way.
4. **QoE-preservation.** The metric is a hard decode-throughput floor
   `r_QoE` in tok/s (tested: 5 and 10 tok/s, Table 2; Fig. 13 sweeps
   targets), plus TTFT protected by max-frequency prefill and a ≤42 °C
   shell limit (§2.1 QoE paragraph; §4.4–4.5). Tolerance is binary:
   achieved ≥ target (points on/above y=x in Fig. 13), enforced by online
   feedback stepping up the Pareto list when instantaneous rate drops
   below target (Algorithm 2). Yes — by construction tok/s above the floor
   is declared non-binding for UX, justified by cited consumption rates
   (users read/listen ≈4.8/3.3 tok/s, §1 citing Liu et al. 2024) rather than
   by any user study of their own. Note the floor is a *target-relative*
   definition: in §6.4, 10 tok/s is chosen to match display rate, making
   end-to-end duration constant — QoE-preservation there partly means
   "decode no longer determines task duration".
5. **Disclosure practice / "at the wall" wording.** Our Frame discloses
   NPU clock distribution (hard requirement, sidecar-derived) but nothing
   about DDR/mem clock or governor state (this repo's FRAME-SPEC). EnerInfer
   shows throughput, power, *and their ranking* are joint, non-monotonic
   functions of (NPU level × DDR level × model) (§3 Observation 2, Figs.
   5–8). Implications: (a) DDR/mem frequency should be captured alongside
   NPU clock per capture — or its absence disclosed with reason, mirroring
   the existing hard-clock rule — because a DRAM floor quoted at one DDR
   state does not transfer to another; (b) prefill-vs-decode clock phases
   differ by design (§5), so a single window distribution can mix two
   regimes — phase-split clock disclosure is the honest form; (c) any
   R_agg band claim is implicitly "*at the measured DDR state*": if DDR
   clock drops, both achievable tok/s and the GB/s floor move, and R_agg
   diagnosed against a max-clock floor would read as inefficiency that is
   really a moved floor. For "at the wall": EnerInfer's own ladder —
   component tok/J gains up to +65% collapsing to 4.2–11% whole-device
   (§6.4) — shows an at-the-wall claim must name its plane (NPU+Mem vs
   whole device vs wall), its QoE floor, and what else was running/fixed
   (display duration fixed in §6.4), or it smuggles component-plane gains
   into a wall-plane number.
6. **Ecosystem gaps exposed.** (i) No component-level power sensing on
   commercial devices — the paper needs in-house ADC shunt monitors and
   idle-subtracted external metering (§1 C1, §6); (ii) no NPU utilization/
   performance counters on mobile NPUs, forcing black-box ML prediction
   instead of white-box modeling (§2.2, §4.2–4.3); (iii) closed inference
   engines/NPU internals block operator-level analysis (§1, §4.2);
   (iv) no stable cross-model efficiency ranking, so even frequency
   *tables* don't transfer (§3 Fig. 5); (v) frequency control on Linux is
   a voting/governor negotiation (sysfs, PM QoS), not a deterministic set —
   the *effective* level during a capture is whatever the max voter said
   (§5). *Hypothesis (for this repo):* on XDNA2 the driver sensor path
   gives NPU power+clock (per README) — the missing planes are DDR clock,
   DDR power, and effective-governor state, i.e. exactly the axes (i)/(v)
   above; whether `/sys` exposes them on Ryzen AI is unverified here.

### Gaps

- No absolute NPU/DDR frequencies, voltages, or bandwidths anywhere;
  levels are ordinal only — transfer to XDNA2 (amdxdna clocks, 50 GB/s
  floor) cannot be computed from this paper.
- Laptop SoC/NPU and phone SoCs unnamed; engines for phones/laptop are an
  "in-house" framework — results are not reproducible or attributable to a
  vendor stack from the text.
- No per-component (NPU vs DDR) power split in text; Fig. 1 bars only.
- "QoE" is a throughput floor + temperature cap; no accuracy, latency-
  distribution, or human-perception measurement. TTFT claimed protected
  (max-freq prefill) but not tabulated.
- Efficiency is defined over NPU+Mem only (§3); whole-device and wall
  planes appear only in §6.4 for two phone scenarios + laptop.
- No discussion of whether lowering DDR frequency reduces effective
  bandwidth or saves power at constant bandwidth (Q1 above).

### Feature candidates

- Frame: capture DDR/mem clock (distribution, phase-split prefill/decode)
  alongside NPU clock; disclose absence with reason, hard-rule style.
- Frame: disclose effective governor/voter state or at least that clock
  levels are governor-negotiated, not set — i.e. measured, not commanded.
- Bound/R_agg wording: qualify bands with the DDR state at capture
  ("at max DDR clock" / measured distribution) since the floor is
  clock-state-dependent.
- Any "at the wall" / energy claim: plane label (NPU, NPU+Mem, whole
  device, wall) + QoE floor + duration/fixed-load context, per §6.4's
  dilution pattern.

### Errata-notes (vs the one-line description)

One-line: "EnerInfer: Energy-Aware On-Device LLM Inference — NPU/DDR
frequency scaling preserves QoE while improving energy efficiency on
phones/laptop/dev board." Accurate in outline; needs four sharpenings:
(1) only *decode* is scaled — prefill stays at max frequency (§5);
(2) "preserves QoE" means meeting an operator-set tok/s floor (tested
5/10 tok/s) and a 42 °C shell cap, not measured user experience (§§2.1,
4.5, 6.2); (3) headline gains (+65%/+12%/+24%) are NPU+Mem-plane tok/J —
whole-device savings are 4.2–11% (§6.4); (4) the "laptop" is unspecified
and there is **no XDNA2/AMD result** — the board is Orange Pi 5 Pro/RKLLM
(§§5–6). Also note the abstract's laptop figure (12%) vs Table 2's
10–15% range at QoE=5 (§6.2) — both are in v2; cite Table 2 for per-model
numbers.
