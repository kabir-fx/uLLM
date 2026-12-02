#!/usr/bin/env bash
# A routed stack for bench.session (decision 0054): one `ullm serve` replica per port, then
# the router on PORT with --policy POLICY once every replica answers /health. The session
# stops the stack as one process group, as it stops any target.
#
#   scripts/routed.sh PORT POLICY REPLICA_PORT... -- SERVE_ARG...
#
# Written for the bash 3.2 that macOS ships.
set -euo pipefail
cd "$(dirname "$0")/.."

usage() {
  echo "usage: scripts/routed.sh PORT POLICY REPLICA_PORT... -- SERVE_ARG..." >&2
  exit 2
}
[ $# -ge 4 ] || usage
port=$1 policy=$2
shift 2
replicas=()
while [ $# -gt 0 ] && [ "$1" != -- ]; do
  replicas+=("$1")
  shift
done
[ $# -gt 0 ] && [ ${#replicas[@]} -gt 0 ] || usage
shift
serve=("$@")

bin=$(mktemp -d)
pids=()
# A background job of a script ignores SIGINT, so the stack stops on the TERM sent here. The
# wait keeps the ports busy until every child has exited, so the next stack can bind them.
stop() {
  trap - EXIT INT TERM
  kill ${pids[@]+"${pids[@]}"} 2>/dev/null || true
  wait 2>/dev/null || true
  rm -rf "$bin"
}
trap stop EXIT
trap 'exit 130' INT TERM
(cd router && go build -o "$bin/ullm-router" ./cmd/ullm-router)

# A replica that cannot bind exits, but a stale server on its port would answer /health in
# its place.
for p in "${replicas[@]}"; do
  if (exec 3<>"/dev/tcp/127.0.0.1/$p") 2>/dev/null; then
    echo "routed.sh: port $p is already in use" >&2
    exit 1
  fi
done

flags=()
for p in "${replicas[@]}"; do
  .venv/bin/ullm serve --port "$p" ${serve[@]+"${serve[@]}"} &
  pids+=($!)
  flags+=(--replica "127.0.0.1:$p")
done

for i in "${!replicas[@]}"; do
  until curl -fs "http://127.0.0.1:${replicas[$i]}/health" >/dev/null; do
    if ! kill -0 "${pids[$i]}" 2>/dev/null; then
      echo "routed.sh: the replica on ${replicas[$i]} exited before it was healthy" >&2
      exit 1
    fi
    sleep 0.2
  done
done

"$bin/ullm-router" --port "$port" --policy "$policy" "${flags[@]}" &
pids+=($!)
wait "${pids[${#pids[@]}-1]}"
