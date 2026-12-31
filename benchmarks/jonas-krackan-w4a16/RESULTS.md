# Krackan W4A16 GEMM on the open stack — container-lane result (2026-12-31)

**Status: PASS on the Ubuntu 26.04 apt path (first candidate).** The Ryzen AI 7
PRO 350 (Krackan, `NPU Krackan 1`, `1022:17f0`) ran Jonas's W4A16 GEMM example
unchanged on the repo-pinned mlir-aie 1.4.1 + Peano 21 toolchain inside a
container built from `Containerfile`. CPU-reference PASS at 512³, 2048³ (4 and
8 columns), and 2048×4096×4096. Deliverable: `PR-DRAFT.md` (nothing posted).

## Truth table

| # | Check | Result | Evidence |
|---|---|---|---|
| TC0 | docker build/run | **PASS** — image `jonas-w4a16:krackan` builds; `docker run` returns 0 | `artifacts/01-build.log`, `./run.sh bash -c ...` |
| TC1 | toolchain | **PASS** — Python 3.14.4 (exact lock), `import pyxrt` + `import aie` OK; mlir-aie 1.4.1, Peano 21.0.0.2026080301+c9c5ecb7, torch 2.13.0+cpu | `artifacts/02c-versions.log`, `artifacts/03-test-packing.log` |
| TC2 | device visible | **PASS** — `NPU Krackan 1`, `1022:17f0`, BDF `0000:c5:00.1`, IRON cols 8 / rows 6 (4 core rows), FW 1.1.2.64, amdxdna 7.3.11-arch1-2, XRT 2.21.75 | `artifacts/02a-xrt-smi-examine.log`, `artifacts/02b-device-pyxrt-sysfs.log` |
| TC3 | packer sanity | **PASS** — both bit-exactness cases pass | `artifacts/03-test-packing.log` |
| TC4 | smoke 512³ 4col | **PASS** — max normalized err 1.067e-2 < 5e-2; NPU 221.3 µs avg; 1.21 TOPS | `artifacts/04-smoke-512-4col.log` |
| TC5 | main 2048³ 4col | **PASS** — err 8.952e-3; NPU 5811.1 µs (2.96 TOPS); repeat 5848.4 µs (2.94 TOPS) | `artifacts/05-main-2048-4col.log` |
| TC6 | 8-col 2048³ | **PASS** — dev.cols=8; err 8.952e-3; NPU 2962.4 µs; 5.80 TOPS | `artifacts/06-main-2048-8col.log` |
| TC6b | optional 2048×4096×4096 8col | **PASS** — err 8.992e-3; NPU 11653.9 µs; 5.90 TOPS | `artifacts/07-opt-2048x4096x4096-8col.log` |
| TC7 | deliverable | **PR-DRAFT.md** written (no GitHub posting) | this directory |

## Environment (all inside the container)

- **Host:** Lenovo 21QQS1D400, AMD Ryzen AI 7 PRO 350 w/ Radeon 860M, 16
  logical CPUs, 14.6 GiB RAM; Arch Linux, kernel `7.3.11-arch1-2`, in-tree
  `amdxdna` untouched. `--memory 12g --cpus 6` on the container.
- **Base image:** `ubuntu:26.04@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd`
  (Ubuntu 26.04.1 LTS, glibc 2.43). Image ID
  `sha256:8d5e10481cd0f6bcbe5c676f513c40457ef461e5d4015135370152740742ab80`,
  **size 5.07 GB** (`5,066,750,994` bytes). Retained in place (reusable; below
  the ~10 GB cap, 28 GB free on `/`).
- **apt packages (Ubuntu 26.04 archive):**
  `python3.14=3.14.4-1ubuntu0.2`, `python3.14-venv=3.14.4-1ubuntu0.2`,
  `python3-xrt=1:2.21.75+dfsg-4`, `libxrt2=1:2.21.75+dfsg-4`,
  `libxrt-npu2=1:2.21.75+dfsg-4`, `libxrt-utils-npu=1:2.21.75+dfsg-4`,
  `git=1:2.53.0-1ubuntu1.2`, `ca-certificates=20261130ubuntu0.26.04.1`,
  `pciutils=1:3.14.0-1build2`.
- **Repo:** `ryzen-npu-linux` at `9f05d55d859a57e00ff53e9dcc09f62d6effc0a9`.
- **Toolchain (installed by the repo's `scripts/setup-mlir-aie.sh`):**
  - mlir-aie `v1.4.1`, commit `601fc859532f2539bebb33ac89139584c76ae8a2`
  - `mlir_aie-1.4.1-cp314-cp314-manylinux_2_35_x86_64.whl`,
    sha256 `ad8b151b36106f9fd23ead23bb49610b15693e76d1f5cab61a4bbf48b308b045`
  - Peano `llvm_aie-21.0.0.2026080301+c9c5ecb7-py3-none-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl`,
    sha256 `5a6c27c5517244040a4dc34e0c1fa976f2bdb6e14b29a35542236f66e89b1375`;
    `clang version 21.0.0 ... c9c5ecb7...`
  - Python 3.14.4 venv; `pyxrt.cpython-314-x86_64-linux-gnu.so` symlinked from
    `/usr/lib/python3/dist-packages/`; `torch==2.13.0+cpu`, `numpy==2.6.0`,
    `ml_dtypes==0.7.0`, `pip==26.2.1`, `wheel==0.48.0` (full list in
    `artifacts/03-test-packing.log`).
- **Device:** `NPU Krackan 1`, PCI `1022:17f0` rev 20, BDF `0000:c5:00.1`,
  sub-vendor/device `0x17aa:0x512e`, NPU FW `1.1.2.64`, driver
  `amdxdna` in-tree `7.3.11-arch1-2`, XRT `2.21.75`.
  IRON `get_current_device()` → `NPU2`, **cols 8, rows 6** (4 core rows +
  MemTile + shim). `xrt-smi examine --report platform`: Power Mode `Default`,
  Total Columns 8.

## Measured table (conditions)

Conditions for every row: Ubuntu 26.04.1 container, XRT 2.21.75, FW 1.1.2.64,
kernel 7.3.11-arch1-2, mlir-aie 1.4.1 (IRON) + Peano 21, `--n-aie-cols` as
listed, `@iron.jit` cache cleared (`rm -rf ~/.npu/cache`) before each distinct
shape, example defaults (warmup 5, iters 20, seed 1726250518), NPU time is the
runtime's on-NPU average (min/max over iters). Ambient: AC online, CPU governor
`powersave`, loadavg ~0.7–0.9, acpitz ~48–51 °C. NPU clock is not exposed by
XRT 2.21.75 or sysfs (`max_clock_frequency_mhz` → "No such query request (72)" ;
no NPU hwmon); the earlier host measurement (~1808 MHz) is carried as context
only.

| Shape M×K×N | Cols | NPU avg µs (min/max) | End-to-end avg µs | TOPS | max err / \|A\|\|B\| | Verdict |
|---|--:|--:|--:|--:|--:|---|
| 512³ | 4 | 221.3 (193.3 / 301.5) | 384.3 | 1.21 | 1.067e-2 | PASS |
| 2048³ | 4 | 5811.1 (5603.4 / 6418.1) | 6454.9 | 2.96 | 8.952e-3 | PASS |
| 2048³ (repeat, cache kept) | 4 | 5848.4 (5592.4 / 6538.7) | 6377.6 | 2.94 | 8.952e-3 | PASS |
| 2048³ | 8 | 2962.4 (2911.4 / 3212.7) | 3432.2 | 5.80 | 8.952e-3 | PASS |
| 2048×4096×4096 | 8 | 11653.9 (11221.5 / 11998.3) | 12411.2 | 5.90 | 8.992e-3 | PASS |

`max |got−ref| / (|A| @ |Bdq|)` is the example's PASS gate (< 5e-2). Repeat
spread at 2048³ 4-col: 0.6% on NPU average; identical errors (deterministic
values).

### Comparison with the Strix Point reference (README, same stack)

| Shape | Cols | Strix Point (README) | Krackan (this run) | Delta |
|---|--:|--:|--:|--:|
| 2048³ | 4 | 5.76 ms, 2.98 TOPS | 5.811 ms, 2.96 TOPS | −0.7% TOPS |
| 2048³ | 8 | 2.89 ms, 5.94 TOPS | 2.962 ms, 5.80 TOPS | −2.4% TOPS |
| 2048×4096×4096 | 8 | 11.0 ms, 6.24 TOPS | 11.65 ms, 5.90 TOPS | −5.4% TOPS |

4→8 column scaling on Krackan is 1.96× (5.811 → 2.962 ms), matching Strix's
~1.99× compute-bound scaling. Krackan behaves as the same 4×8 AIE2P array,
within a few percent of the Strix reference at the same XRT toolchain. (512³
was run at 4 columns here; Strix's 158 µs is an 8-column figure, so not an
apples-to-apples compare.)

## What worked and what was ruled out

- **Path that worked:** candidate 1 — Ubuntu 26.04 base + native apt packages
  (`python3.14` 3.14.4, `python3-xrt`, `libxrt-utils-npu`, `libxrt-npu2`,
  `libxrt2`, XRT 2.21.75) + repo's `setup-mlir-aie.sh`. `import aie`, `import
  pyxrt`, `xrt-smi examine`, `xrt-smi examine --report platform`, and the
  `.npu` device all worked first try.
- **Fallback NOT needed:** Ubuntu 24.04 + pjsalty XRT 2.26.89 debs / Python 3.14
  cp312 risk was not attempted because candidate 1 cleared every gate.
- **Host quirk worked around (not a container failure):** the Docker default
  bridge cannot reach DNS (`192.168.88.1:53`) nor the external network from this
  host's bridge namespace, while `--network host` works. `docker build` and
  `docker run` therefore use `--network host` (already set in `run.sh`, and
  recorded in `Containerfile`). No host network/daemon config was changed.
- **What remains unknown / next step:** (1) the IREE graph path
  (`verify-stack.sh --quick`) was not built/run in this container — only the
  mlir-aie/IRON W4A16 example is verified; the proposed `detect-npu.sh`
  Krackan mapping in `PR-DRAFT.md` is conditional on that result. (2) NPU clock
  and real power/energy are not exposed through XRT 2.21.75 sysfs; would need a
  newer XRT or external power measurement. (3) `2048×4096×4096` was tested at
  8 columns only, as in the reference.

## Reproduction

```bash
# build (--network host for the bridge-DNS workaround)
docker build --network host -f Containerfile -t jonas-w4a16:krackan .
# run one shape (clear cache before each distinct shape)
./run.sh bash -c 'rm -rf ~/.npu/cache &&
  cd /opt/ryzen-npu-linux/examples/mlir-aie/w4a16_gemm &&
  source /opt/ryzen-npu-linux/scripts/mlir-aie-env.sh &&
  python w4a16_gemm.py -M 2048 -K 2048 -N 2048 --n-aie-cols 8'
```

## Footprint / cleanup

- Image `jonas-w4a16:krackan` retained (5.07 GB); docker build cache present but
  no containers left running from this work item.
- Scratch work dir `/tmp/wi-jonas-w4a16` (clones, downloaded
  `iree-amd-aie` tarball 950 KB, build logs) removed after copying logs to
  `artifacts/`. Host package state, driver, and firmware were not touched;
  no packages installed on the host; nothing posted to GitHub.
