#!/usr/bin/env bash
# Install the B4 baselines that live outside uv.lock (decision 0054): vllm-mlx and vllm-metal
# from their own pinned projects in bench/baselines/, and Ollama's Qwen3-1.7B weights. Ollama
# itself is a Homebrew install. Safe to run again.
#
#     scripts/baselines.sh
set -euo pipefail

OLLAMA_MODEL=qwen3:1.7b-fp16
OLLAMA_PORT=8199

for project in bench/baselines/vllm-mlx bench/baselines/vllm-metal; do
  uv sync --locked --project "$project"
done

command -v ollama >/dev/null || { echo "ollama is not installed: brew install ollama" >&2; exit 2; }
log=$(mktemp)
OLLAMA_HOST=127.0.0.1:$OLLAMA_PORT ollama serve >"$log" 2>&1 &
server=$!
trap 'kill "$server" 2>/dev/null; rm -f "$log"' EXIT
for _ in $(seq 1 30); do
  curl -sf "http://127.0.0.1:$OLLAMA_PORT/api/version" >/dev/null && break
  sleep 1
done
OLLAMA_HOST=127.0.0.1:$OLLAMA_PORT ollama pull "$OLLAMA_MODEL"
