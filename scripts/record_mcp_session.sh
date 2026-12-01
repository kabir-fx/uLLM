#!/usr/bin/env bash
# Record Claude Code using `ullm mcp` (decision 0052, A4's proof): two `ullm serve --fake`
# replicas behind the router, a client sending chat requests, and one `claude -p` session
# that may call only the ullm tools. Writes <out>/session.jsonl (the stream-json events
# after the init event, which holds local paths) and <out>/transcript.md.
#
#     scripts/record_mcp_session.sh <out>
#
# The session runs in an empty directory under /tmp/ullm-mcp-session with no built-in tools
# and no setting sources, so it reads none of your files or instructions. The script refuses
# output that holds your home path or user name.
set -euo pipefail

WORK=/tmp/ullm-mcp-session
MODEL=claude-opus-5-5
PROMPT="You are connected to a running uLLM through the ullm MCP tools. Use only those tools.
1. Which replicas run behind the router, and with what admission limits?
2. How full is each replica's KV pool, and which requests are active or ended recently?
3. What is the latest committed benchmark run? Summarise it in two sentences.
4. Lower max_num_seqs on the second replica to 4, then confirm the change with config."

out=${1:?usage: scripts/record_mcp_session.sh <out>}
repo=$(git rev-parse --show-toplevel)
[[ -e $out ]] && { echo "refusing: $out exists" >&2; exit 2; }
for port in 8000 8001 8002; do
  if lsof -iTCP:$port -sTCP:LISTEN >/dev/null 2>&1; then
    echo "refusing: something listens on port $port" >&2; exit 2
  fi
done
rm -rf "$WORK"
mkdir -p "$WORK/cwd" "$out"
out=$(cd "$out" && pwd)

pids=()
cleanup() { kill "${pids[@]}" 2>/dev/null || true; wait 2>/dev/null || true; }
trap cleanup EXIT

wait_for() { # wait_for <url> <text>
  for _ in $(seq 300); do
    curl -sf "$1" | grep -q "$2" && return 0
    sleep 0.1
  done
  echo "timed out waiting for $1" >&2; exit 1
}

(cd "$repo/router" && go build -o "$WORK/ullm-router" ./cmd/ullm-router)
for port in 8001 8002; do
  (cd "$repo" && uv run --locked ullm serve --fake --port $port) >"$WORK/serve-$port.log" 2>&1 &
  pids+=($!)
done
"$WORK/ullm-router" --replica 127.0.0.1:8001 --replica 127.0.0.1:8002 \
  >"$WORK/router.log" 2>&1 &
pids+=($!)
wait_for http://127.0.0.1:8001/health alive
wait_for http://127.0.0.1:8002/health alive
wait_for http://127.0.0.1:8000/health '"healthy":true'

(cd "$repo" && uv run --locked python - <<'EOF') >"$WORK/load.log" 2>&1 &
import time

import httpx2

body = {"model": "fake", "messages": [{"role": "user", "content": "hello"}], "max_tokens": 200}
while True:
    httpx2.post("http://127.0.0.1:8000/v1/chat/completions", json=body, timeout=30)
    time.sleep(0.5)
EOF
pids+=($!)

cat >"$WORK/mcp.json" <<EOF
{"mcpServers": {"ullm": {"command": "uv", "args": ["run", "--locked", "--project", "$repo",
  "ullm", "mcp", "--url", "http://127.0.0.1:8000", "--bench-dir", "$repo/bench/results"]}}}
EOF

(cd "$WORK/cwd" && claude -p "$PROMPT" --model $MODEL --mcp-config "$WORK/mcp.json" \
  --strict-mcp-config --setting-sources "" --tools "" --allowedTools "mcp__ullm__*" \
  --no-session-persistence --output-format stream-json --verbose) >"$WORK/raw.jsonl"

grep -v '"subtype":"init"' "$WORK/raw.jsonl" >"$out/session.jsonl"
(cd "$repo" && uv run --locked python scripts/render_mcp_session.py "$out/session.jsonl" "$PROMPT") \
  >"$out/transcript.md"
if grep -lF -e "$HOME" -e "$(whoami)" "$out"/*; then
  echo "refusing: the files above hold your home path or user name" >&2; exit 1
fi
echo "wrote $out/session.jsonl and $out/transcript.md; read both before you commit them"
