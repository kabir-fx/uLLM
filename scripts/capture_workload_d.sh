#!/usr/bin/env bash
# Record workload D's agent sessions (decision 0051): opencode works on four tasks in copies
# of this repo, through `ullm-router --record`, with `ullm serve` on Qwen3-8B 4-bit as the
# only replica. mlx_lm.server sends no headers while it prefills, so the router's 30 s
# first-byte timeout cut opencode's first 8,000-token requests. Writes <out>/trace.jsonl and <out>/capture.json, then names the next step.
#
#     scripts/capture_workload_d.sh <out> [<commit>]
#
# opencode runs with HOME under /tmp/ullm-workload-d, so no body carries your home path or
# your own agent instructions. Its bash tool may only run ls, cat and grep, which can still read
# outside the copies, so read the trace before you commit it. rg --pre runs a program and
# git diff --output writes anywhere, so neither is allowed. It may edit the copies.
set -euo pipefail

OPENCODE_VERSION=1.19.6
MODEL_KEY=qwen3-8b-4bit
WORK=/tmp/ullm-workload-d
ROUTER_PORT=8000
REPLICA_PORT=8001
TASKS=(
  "Read src/ullm/core/block_manager.py and explain in five bullet points how a block is freed and later reused. Do not edit any file."
  "Find the function in the router that chooses a replica for a request. Add a one-line comment above it that names decision 0048."
  "List the Makefile targets that need a downloaded model, and for each say what it runs. Do not edit any file."
  "In bench/loadgen.py, rename the local variable reply in the function send to answer, everywhere it appears in that function."
)

out=${1:?usage: scripts/capture_workload_d.sh <out> [<commit>]}
commit=$(git rev-parse "${2:-HEAD}")
repo=$(git rev-parse --show-toplevel)
[[ -e $out ]] && { echo "refusing: $out exists" >&2; exit 2; }
for port in $ROUTER_PORT $REPLICA_PORT; do
  if lsof -iTCP:$port -sTCP:LISTEN >/dev/null 2>&1; then
    echo "refusing: something listens on port $port" >&2; exit 2
  fi
done
mkdir -p "$out"
out=$(cd "$out" && pwd)
rm -rf "$WORK/home" "$WORK"/s[0-9] "$WORK/failed"
mkdir -p "$WORK/home"

(cd "$repo" && uv run --locked python scripts/fetch_models.py $MODEL_KEY >/dev/null)
(cd "$repo/router" && go build -o "$WORK/ullm-router" ./cmd/ullm-router)
if [[ $("$WORK/tool/node_modules/.bin/opencode" --version 2>/dev/null) != "$OPENCODE_VERSION" ]]; then
  npm install --silent --no-fund --no-audit --prefix "$WORK/tool" "opencode-ai@$OPENCODE_VERSION"
fi
for i in "${!TASKS[@]}"; do
  mkdir -p "$WORK/s$i"
  git -C "$repo" archive "$commit" | tar -x -C "$WORK/s$i"
done

cat >"$WORK/opencode.json" <<EOF
{
  "\$schema": "https://opencode.ai/config.json",
  "autoupdate": false,
  "share": "disabled",
  "model": "router/default_model",
  "provider": {
    "router": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "ullm-router",
      "options": {"baseURL": "http://127.0.0.1:$ROUTER_PORT/v1", "apiKey": "none"},
      "models": {"default_model": {"name": "Qwen3-8B 4-bit", "tool_call": true, "limit": {"context": 40960, "output": 8192}}}
    }
  },
  "permission": {
    "edit": "allow",
    "webfetch": "deny",
    "bash": {"*": "deny", "ls*": "allow", "cat *": "allow", "grep *": "allow"}
  }
}
EOF

pids=()
cleanup() { for p in "${pids[@]}"; do kill "$p" 2>/dev/null || true; done; }
trap cleanup EXIT

(cd "$repo" && exec uv run --locked ullm serve --model $MODEL_KEY --port $REPLICA_PORT \
  --served-model-name default_model --telemetry off) >"$WORK/ullm.log" 2>&1 &
pids+=($!)
until curl -sf "http://127.0.0.1:$REPLICA_PORT/health" >/dev/null; do sleep 2; done

"$WORK/ullm-router" --port $ROUTER_PORT --replica "127.0.0.1:$REPLICA_PORT" --record "$out/trace.jsonl" \
  2>"$out/router.log" &
router=$!
until curl -sf "http://127.0.0.1:$ROUTER_PORT/health" | grep -q '"healthy":true'; do sleep 1; done

run_task() {
  local i=$1
  (cd "$WORK/s$i" && HOME="$WORK/home" XDG_CONFIG_HOME="$WORK/home/.config" \
    XDG_DATA_HOME="$WORK/home/.local/share" XDG_CACHE_HOME="$WORK/home/.cache" \
    OPENCODE_CONFIG="$WORK/opencode.json" \
    "$WORK/tool/node_modules/.bin/opencode" run "${TASKS[$i]}") >"$WORK/s$i.log" 2>&1 \
    || { echo "task $i exited $?: see $WORK/s$i.log" >&2; touch "$WORK/failed"; }
}
# Two lanes, the second 30 s behind, so sessions overlap without two 8B prompts per lane.
(run_task 0; run_task 2) &
lane_a=$!
(sleep 30; run_task 1; run_task 3) &
lane_b=$!
wait $lane_a $lane_b

kill -TERM $router
wait $router || { echo "the router exited $?: see $out/router.log" >&2; exit 1; }
revision=$(cd "$repo" && uv run --locked python -c "from ullm.models import MODELS; s = MODELS['$MODEL_KEY']; print(f'{s.repo}@{s.revision}')")
uv run --locked python - "$out/capture.json" "$OPENCODE_VERSION" "$revision" "$commit" "${TASKS[@]}" <<'EOF'
import json, sys
path, version, revision, commit, *tasks = sys.argv[1:]
capture = {
    "agent": f"opencode {version}",
    "model": f"{revision} on ullm serve at {commit[:7]}",
    "commit": commit,
    "tasks": tasks,
    "script": "scripts/capture_workload_d.sh",
}
open(path, "w").write(json.dumps(capture, indent=1) + "\n")
EOF
[[ -e $WORK/failed ]] && { echo "a task failed: the trace is incomplete" >&2; exit 1; }
echo "next: uv run python -m bench.make_workload_d $out/trace.jsonl --capture $out/capture.json"
