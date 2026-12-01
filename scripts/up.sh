#!/usr/bin/env bash
# make up (decision 0050): three `ullm serve $UP_SERVE` replicas on 8001-8003, the router on
# 8000, the launcher's control process on 8090, and the terminal on 5173. Ctrl-C stops them
# all; so does any one of them exiting. Written for the bash 3.2 that macOS ships.
set -euo pipefail
cd "$(dirname "$0")/.."

: "${UP_SERVE?set UP_SERVE, for example --fake}"
read -r -a serve <<<"$UP_SERVE"

if [ ! -x terminal/node_modules/.bin/vite ]; then
  echo "make up: run pnpm -C terminal install first" >&2
  exit 2
fi

uv sync --locked --quiet
bin=$(mktemp -d)
pids=()
stop() {
  trap - EXIT INT TERM
  kill ${pids[@]+"${pids[@]}"} 2>/dev/null || true
  wait 2>/dev/null || true
  rm -rf "$bin"
}
trap stop EXIT
trap 'exit 130' INT TERM
(cd router && go build -o "$bin/ullm-router" ./cmd/ullm-router)

for port in 8001 8002 8003; do
  .venv/bin/ullm serve --port "$port" "${serve[@]}" &
  pids+=($!)
done
"$bin/ullm-router" &
pids+=($!)
.venv/bin/python -m bench.control --target http://127.0.0.1:8000 &
pids+=($!)
(cd terminal && exec node_modules/.bin/vite --logLevel warn) &
pids+=($!)

# The router answers /health at once; each replica is up once its own /health passes.
up=
for _ in $(seq 600); do
  if curl -fs http://127.0.0.1:8000/health | grep -qv '"healthy":false'; then
    up=1
    break
  fi
  sleep 0.2
done
echo
if [ -z "$up" ]; then
  echo "make up: a replica is still down after 120 s; see http://127.0.0.1:8000/health" >&2
fi
echo "make up: open http://127.0.0.1:5173/?live=http://127.0.0.1:8000/telemetry/stream"
echo "make up: Ctrl-C stops everything"

while true; do
  for pid in "${pids[@]}"; do
    if ! kill -0 "$pid" 2>/dev/null; then
      echo "make up: process $pid exited; stopping the rest" >&2
      exit 1
    fi
  done
  sleep 1
done
