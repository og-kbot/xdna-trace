#!/bin/bash
# WO-3 embeddings servers: one server live at a time (background-load
# discipline). Usage: embed-servers.sh {cpu|igpu}
set -u
BIN_CPU=/usr/bin/llama-server
BIN_VK="${LLAMA_VK_BIN:-/home/og-kbot/labs/projects/llama-vulkan-build/build/bin/llama-server}"
GGUF="${EMBED_GGUF:-/home/og-kbot/models/gguf/embeddinggemma-300M-Q8_0.gguf}"
FLAGS="--embeddings -c 2048 -b 2048 -ub 2048 --parallel 1"
case "$1" in
  cpu)  exec setsid nohup "$BIN_CPU" -m "$GGUF" $FLAGS --port 13308 \
          > /tmp/wo3-embed-cpu.log 2>&1 < /dev/null & ;;
  igpu) exec setsid nohup "$BIN_VK" -m "$GGUF" $FLAGS -ngl 99 --port 13309 \
          > /tmp/wo3-embed-igpu.log 2>&1 < /dev/null & ;;
  *) echo "usage: $0 cpu|igpu" >&2; exit 2 ;;
esac
