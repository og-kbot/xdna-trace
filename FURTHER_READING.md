# References

Citation list for the XDNA2 research corpus. Entries are neutral
citations: authors, venue, link, and a relevance tag for xdna-trace.
Analysis archive: git history. Requirement derivations: docs/REQUIREMENTS.md. Provenance: entries 1–14 from the original
harvest (2026-12); 15–20 from the wave-2 coverage audit; 21–23 from
the Exa dashboard audit; 24–27 from the AI-assisted web-research wave
(2026-12-29, ecosystem-gap targeting).

## Original harvest

1. Binder, Low, Low. Architecture-Aware Models of AI Engines for High-Performance Matrix Matrix Multiplication. ICPP '25. https://doi.org/10.1145/3754598.3754612 — [floors]
2. Taka, Roesti, Melber, Vasireddy, Denolf, Marculescu. Striking the Balance: GEMM Performance Optimization Across Generations of Ryzen AI NPUs. arXiv:2512.13282. https://arxiv.org/abs/2512.13282 — [floors][bw-basis]
3. Wang et al. Programming AMD XDNA NPUs with Open-source Compiler Tools: A FlashAttention Case Study. arXiv:2609.21264. https://arxiv.org/abs/2609.21264 — [fusion-mapping]
4. Hunhoff et al. Efficiency, Expressivity, and Extensibility in a Close-to-Metal NPU Programming Interface (IRON). FCCM '25. https://arxiv.org/abs/2504.18430 — [stack]
5. MLIR-AIE Programming Guide: Compilation Stages. https://xilinx.github.io/mlir-aie/dev/programming_guide/compilation_stages/ — [stack]
6. AMD. accel/amdxdna driver documentation (amdnpu.rst). https://kernel.org/doc/html/latest/accel/amdxdna/amdnpu.rst — [driver]
7. Linux kernel drivers/accel/amdxdna (aie2_ctx.c; include/trace/events/amdxdna.h). https://raw.githubusercontent.com/torvalds/linux/master/drivers/accel/amdxdna/aie2_ctx.c — [tracepoints]
8. AMD. xdna-driver UAPI header (src/include/uapi/drm_local/amdxdna_accel.h). https://github.com/amd/xdna-driver — [uapi]
9. Singh, Purini. AIEHalide: Compiling Halide to Spatial NPU Dataflow with Constrained Autoscheduling. PACT '26. https://pact2026.github.io/program/papers/pact26-final56.pdf — [disclosure][overhead-term]
10. VLIW Scheduling: Timing Is All You Need. SC '26 poster. https://sc26.supercomputing.org/proceedings/posters/poster_files/rpost313s2-file3.pdf — [disclosure]
11. Jung, Singh, Melber, Denolf, Conti, Benini. STEEL: Sparsity-Aware Fused Attention for Energy-Efficient Long-Sequence Inference on AMD's XDNA NPU. arXiv:2607.09385. https://arxiv.org/abs/2607.09385 — [workload]
12. Taka et al. GAMA: High-Performance GEMM Acceleration on AMD Versal ML-Optimized AI Engines. arXiv:2504.09688. https://arxiv.org/abs/2504.09688 — [methods, Versal-only numbers]
13. Wang et al. From Loop Nests to Silicon: Mapping AI Workloads onto AMD NPUs with MLIR-AIR. arXiv:2510.14871. https://arxiv.org/abs/2510.14871 — [mapping]
14. Baumstark et al. Does A Fish Need a Bicycle? The Case for On-Chip NPUs in DBMS. CIDR '26. https://www.vldb.org/cidrdb/papers/2026/p24-baumstark.pdf — [workload-class]

## Wave-2 (coverage audit, 2026-12-27)

15. Fine-Grained Energy Assessment of Vision Transformer Operators on Hybrid SoC Platforms: A CPU, iGPU, and NPU Case Study. Applied Sciences, 2026. https://doi.org/10.3390/app16199626 — [energy][hx370]
16. A Power-Centric Methodology to Characterize Edge AI SoC with Limited Telemetry Capabilities. IPDPS-W '26. https://doi.org/10.1109/ipdpsw71298.2026.00052 — [energy][methodology]
17. EnerInfer: Energy-Aware On-Device LLM Inference. arXiv:2606.23001. https://arxiv.org/abs/2606.23001 — [dvfs][counterpoint]
18. OllamaAMDNPU XDNA2 backend changelog (community). https://coryebert.com/OllamaAMDNPU/xdna-npu/ — [peer][two-stack]
19. Performance-Energy Characterization of ML Inference on Heterogeneous Edge AI Platforms. HPEC '25. https://doi.org/10.1109/hpec67600.2025.11196674 — [energy][cautionary]
20. AMD. Methodology to Measure NPU Power Consumption. Vitis AI docs. https://vitisai.docs.amd.com/projects/gen2/en/latest/docs/model_deployment/npu_power_measurement.html — [metrology][board-only]
21. Rosti, Franz. Unlocking the AMD Neural Processing Unit for ML Training on the Client Using Bare-Metal-Programming Tools. arXiv:2504.03083. https://arxiv.org/abs/2504.03083 — [training][x dna1]
22. AMD. accel/amdxdna: Support firmware debug buffer (mainline UAPI, FW_BUF_TRACE/LOG). https://lists.openwall.net/linux-kernel/2025/10/16/1530 — [firmware-trace]
23. DeepWiki: amd/xdna-driver, Context Management and Scheduling. https://deepwiki.com/amd/xdna-driver/3.1-context-management-and-scheduling — [reference, verify against source]

## Wave-3 (AI-assisted web research, 2026-12-29)

24. Coumans et al. (AMD). NPUEval: Optimizing NPU Kernels with LLMs and Open Source Compilers. arXiv:2507.14403. https://arxiv.org/abs/2507.14403 — [kernel-authoring][instrument-gap][llm-agent]
     First quantified evidence for the kernel-authoring instrument gap:
     102 ML operators, evaluated on AMD NPU hardware via the open
     toolchain; frontier LLMs average ~10% even with compiler-in-the-loop
     feedback. Directly relevant to a kernel-agent harness (benchmark +
     eval code exist; a production agent loop on real hardware does not).
25. NexNPU. The Missing Pieces of the NPU Ecosystem (tutorial, incl. slides https://nexnpu.org/slides/npu-stack.pdf and NeuSim design-space tool). https://nexnpu.org/ — [ecosystem-map][open-stack]
     Industry/academia roadmap explicitly enumerating missing pieces
     across NPU design, compiler, system software, and hardware
     prototypes. The stack table is a ready-made checklist to diff
     against the gap ledger; no FLM/XDNA-specific measurements.
26. Hexagon-MLIR: An AI Compilation Stack for Qualcomm's Neural Processing Units. arXiv:2602.19762. https://arxiv.org/html/2602.19762 — [cross-vendor-reference][compiler]
     Qualcomm's open Triton/PyTorch → Hexagon NPU MLIR stack (mega-kernel
     fusion, TCM locality). Cross-vendor comparator for what a mature open
     NPU compiler lane looks like when evaluating mlir-aie/IRON maturity.
27. Zimaspace. ZimaOS on AMD Ryzen AI MAX+ 395 NPU: Hands-On Test and Real-World Limits. https://www.zimaspace.com/docs/hardware/amd-ryzen-ai-npu-on-zimaos — [ecosystem-gap][linux-stack]
     Practitioner assessment: NPU hardware and Windows stack mature;
     Linux official framework path (ONNX RT Vitis-AI EP) non-functional
     (AMD issues #319/#333/#341 open; "model generation not supported on
     Linux"). Evidence for gap class 1: the working Linux lane is the
     open stack (amdxdna + FLM/mlir-aie) — which is where our
     instruments target.

Related non-paper sources: FastFlowLM flm-dev-kit (engine/kernel/Q4NX
converter sources) https://github.com/ROCm/FastFlowLM — [runtime-source];
mcolsen/nputop, live TUI monitor for AMD Ryzen AI NPUs (ioctls on
/dev/accel/accel0; TOPS, clocks, power mode, runtime PM, per-hardware-
context table) https://github.com/mcolsen/nputop — [peer][monitor][two-stack];
model metadata: ~/.config/flm/models/*/config.json + model.q4nx sizes
— [floors].

Bibliography: docs/corpus/refs.bib (canonical BibTeX keys, mirrors
entries 1–27 above). Local PDF archive: docs/corpus/pdf/ (openly
accessible copies; `file` field in refs.bib names the local path).
Note: the name `nputop` is already used by monitors for Ascend
(youyve/nputop, raids-lab/npu-top) and Intel NPU (ZoLArk173/nputop);
any xdna-trace monitor work should avoid the collision.
