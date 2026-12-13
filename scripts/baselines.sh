#!/usr/bin/env bash
# Install the B4 baselines that live outside uv.lock (decision 0055): vllm-mlx and vllm-metal
# from their own pinned projects in bench/baselines/, and Ollama's Qwen3-1.7B Q4_K_M weights. Ollama
# itself is a Homebrew install. Safe to run again.
#
#     scripts/baselines.sh
set -euo pipefail

OLLAMA_VERSION=0.40.17
OLLAMA_MODEL=qwen3:1.7b-q4_K_M
OLLAMA_WEIGHTS=sha256:3d0b790534fe4b79525fc3692950408dca41171676ed7e21db57af5c65ef6ab6
OLLAMA_MANIFEST=$HOME/.ollama/models/manifests/registry.ollama.ai/library/qwen3/1.7b-q4_K_M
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
# `ollama --version` also prints the version of any other running server, so ask this one.
served=$(curl -sf "http://127.0.0.1:$OLLAMA_PORT/api/version" || true)
[ "$served" = "{\"version\":\"$OLLAMA_VERSION\"}" ] ||
  { echo "decision 0055 pins Ollama $OLLAMA_VERSION; ollama serve answered ${served:-nothing}" >&2; exit 2; }
OLLAMA_HOST=127.0.0.1:$OLLAMA_PORT ollama pull "$OLLAMA_MODEL"
grep -q "\"$OLLAMA_WEIGHTS\"" "$OLLAMA_MANIFEST" ||
  { echo "$OLLAMA_MODEL is not the weights decision 0055 measured ($OLLAMA_WEIGHTS)" >&2; exit 2; }
