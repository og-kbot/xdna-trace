#!/usr/bin/env bash
# Run a command inside the Krackan W4A16 container with only the NPU passed
# through. Mirrors the required isolation flags; HOME is /tmp so the mlir-aie
# @iron.jit cache lands in /tmp/.npu/cache (clear it before a new shape).
#
# Usage:
#   ./run.sh                                          # interactive bash
#   ./run.sh bash -c 'cd ... && python w4a16_gemm.py ...'
#
# Env: IMAGE (jonas-w4a16:krackan), NPU_MEMORY (12g), NPU_CPUS (6),
#      DOCKER_NETWORK (--network host by default; set to "" if bridge works).
set -euo pipefail

IMAGE="${IMAGE:-jonas-w4a16:krackan}"
MEMORY="${NPU_MEMORY:-12g}"
CPUS="${NPU_CPUS:-6}"
NETWORK="${DOCKER_NETWORK---network host}"

[ -e /dev/accel/accel0 ] || {
  echo "No /dev/accel/accel0; in-tree amdxdna + firmware must be loaded" >&2
  exit 1
}

args=(
  --rm
  --user "$(id -u):$(id -g)"
  -e HOME=/tmp
  --device /dev/accel/accel0
  --ulimit memlock=-1:-1
  --memory "$MEMORY"
  --cpus "$CPUS"
  --cap-drop ALL
  --security-opt no-new-privileges
  -v "$PWD:/work"
  -w /work
)
# shellcheck disable=SC2206
[ -n "$NETWORK" ] && args+=($NETWORK)
[ -t 0 ] && [ -t 1 ] && args+=(-it)

if [ "$#" -eq 0 ]; then
  exec docker run "${args[@]}" "$IMAGE" bash
fi
exec docker run "${args[@]}" "$IMAGE" "$@"
