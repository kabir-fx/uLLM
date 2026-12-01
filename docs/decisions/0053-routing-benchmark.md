# 0053: Routing benchmark

**Status:** accepted · **Task:** M5-T6 (R5, B2, B5) · **Follows:** 0016, 0035, 0042, 0045, 0046, 0048, 0050, 0051

## Context

- M5-T6: prefix-aware routing against round-robin on workload B with the real engine, hit rate and TTFT, no throughput claim. B2: B is 4–8 concurrent requests sharing a 2–4k-token system prompt. Roadmap 6.7: the replicas share one GPU, so results show routing, not throughput.
- The router has no round-robin rule: 0046 removed it and 0048 left it, with its benchmark, to this task. `Pool.Pick` is prefix then least load; `Lease.ByPrefix` told the metrics and the C2 feed which rule chose. C2's `router.decision.kind` already lists `round_robin` (0050), and the terminal names it.
- `bench.session` starts one command per engine as a process group (`bench.target`), waits for `/health`, and sends to one port. The router answers `/health` at once and `/v1/models` with 503 until a replica is healthy.
- Workload B (`b-session.json`, 0042) has one system prompt in all 256 requests. Each chunk starts its servers anew and sends 8 warm-up requests first, so under either rule both replicas hold that prompt before the measured requests. The author decided (this task): add a variant with 8 system prompts.
- Memory, measured on the M4 with 16 GB, smoke sessions on battery (not B5): one cache-on replica peaked at 5.8 GiB in M3's `b-c8` probes. Two replicas at the defaults peaked at 11.0–13.4 GB summed over the stack at concurrency 8, and swap grew 4.5 GB. A pool must hold one `max_model_len` request (0035): 40,960 tokens, 4.375 GiB for Qwen3-0.6B, so `--kv-pool-gib` cannot go lower. The author decided (this task): add `--max-model-len` to `ullm serve`. One replica under 8 concurrent `b-multi` requests then peaked at 7.1 GiB current against 8.1 GiB uncapped. The rest grows with concurrent rows: the gathered batch KV (0042) and prefill activations. At concurrency 4 the stack peaked at 9.9–10.6 GB, and swap grew 1.9 GB on a laptop on battery that was not idle.

## Decision

1. **Policy.** `ullm-router --policy prefix|round-robin`, default `prefix`. `routing.NewPool(addrs, breaker, policy)`. Under `RoundRobin`, `Pick` takes the candidates (healthy, not tried), starts one later on each call, and leases the first whose breaker admits it. It reads no load and no prefix, and records no key. `Lease.Rule` (`ByLeastLoad`, `ByPrefix`, `ByRoundRobin`) replaces `Lease.ByPrefix`. `ullm_router_routing_decisions_total{kind}` gains `round-robin`; `router.decision` sends `round_robin`.
2. **Routed stack.** `scripts/routed.sh PORT POLICY REPLICA_PORT... -- SERVE_ARG...` builds the router, starts `.venv/bin/ullm serve --port P SERVE_ARG...` per replica port, waits for each `/health` (a replica that exits first fails the script), then starts the router on `PORT`. On exit it sends TERM to every child and waits for them: a background job of a script ignores SIGINT, and the wait keeps the next chunk from finding the replica ports busy. The groups use replica ports 8201 and 8202, two replicas.
3. **Readiness.** `bench.target.ready` polls until `/health` and `/v1/models` both answer 200.
4. **Context cap.** `ullm serve --max-model-len N` (at least 1) builds the runner with `RunnerInfo.capped(N)`: `max_model_len` lowered, refused above the model's own. The runner's ledger, the engine's admission and pool check, and the API's length check read that one value. The groups run each replica with `--max-model-len 8192 --kv-pool-gib 2.1875`: half of one engine's default pool each, so the stack holds the KV of one M3 engine. B's prompts and replies stay under 3,600 tokens.
5. **Workloads.** B is `b-session.json` as M3 ran it. `b-multi.json` (`make_workload_bc`, drawn after the other three files, which stay byte for byte): 256 requests `bm-000`…, 8 system prompts built as B's, 32 requests each, assigned by a seeded shuffle. A cycle of 8 prompts over 2 round-robin replicas would pin each prompt to one replica and give round-robin a prefix router's hit rate.
6. **Sessions.** `bench/groups/m5-b.json` and `m5-b-multi.json`: baseline `round-robin` and its twin, engine `prefix`; concurrency 4, the low end of B2; one stack per chunk; 24 prompts and 8 warm-up requests a chunk; footprint limit 12.5 GB for the stack; the twin gates of M3. `make bench-routing` runs both into `bench/results/m5/{b,b-multi}`, keeping a DISCARDED session as `bench-m3` does.
7. **Report.** `bench.routing` writes `routing.md` per session: per regime and engine, the requests, the mean prompt tokens, the share of prompt tokens the replicas reported as cached (`usage.prompt_tokens_details.cached_tokens`, the measure of `turns.md`), and TTFT p50 and p99. `summary.md` keeps the paired ratios. Neither claims throughput. `docs/CLAIMS.md` gains a row per session.

## Consequences

- Each chunk starts cold, so the figures are a fleet's first 32 requests, not a warm fleet's.
- With one shared prompt, `PrefixSlack` 4 lets prefix routing put all 4 open requests on one replica. The B session measures that hot spot against round-robin's even split.
- A smaller pool evicts sooner. Under round-robin each replica needs all 8 prefixes of `b-multi`; under prefix routing about 4. The pool size is part of the result, stated in every row that cites it.
- `--max-model-len` is a general engine flag: a request over the cap gets 400.
- `ci-router` runs `tests/integration/test_routed_stack.py`: the script with two `--fake` replicas under each policy, and the ports free after the group stops.

## Alternatives

- Three replicas, as `make up`: two at the defaults already swapped.
- Concurrency 8: the stack peaked at 12.5 GB with the cap. 4 is in B2's range.
- Default pools and a fully idle Mac: no engine change, but 11–13.4 GB on 16 GB (the author chose the cap).
- B only: the hit rates would match after the warm-up (the author chose the variant).
- Round-robin as the prefix policy's tie-break with an always-miss table: the decision feed and the metric would call it least load.
- Hit rate from the replicas' telemetry records: two files per chunk, and the client already gets `cached_tokens`.
