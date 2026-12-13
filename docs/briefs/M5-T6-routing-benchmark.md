# M5-T6: Routing benchmark

**State:** DONE at `6331e3e`, shipped as #57. You ran `make bench-routing` on an idle Mac on AC power.
**Decision record:** [0054](../decisions/0054-routing-benchmark.md) (the full design, for agents) · **Spec:** roadmap M5-T6 (R5, B2, B5)

## The goal

The project shows with measured numbers how prefix-aware routing compares with round-robin. The real engine runs behind the router. The numbers are the prefix hit rate and TTFT. This slice makes no throughput claim.

## The problem

- The router has no round-robin rule. Decisions 0046 and 0048 left it for this slice.
- `bench.session` starts one process per engine. A routed stack is two replicas and the router.
- Workload B has one system prompt. After the warm-up, both replicas hold it under either rule, so B alone shows almost no difference. You chose to add a variant with 8 system prompts.
- One replica peaked at 5.8 GiB in the M3 sessions, and this Mac has 16 GiB. So the stack has two replicas, not three.
- The replicas share one GPU. Routing cannot add throughput here, and the results must say so (roadmap 6.7).

## How it works

```
bench.session ──▶ scripts/routed.sh ──┬─▶ ullm serve  (replica 1)
   (one engine)    (one process group) ├─▶ ullm serve  (replica 2)
                                       └─▶ ullm-router --policy <prefix|round-robin>
```

1. `internal/routing` (`Pool`): a new `RoundRobin` policy. Each pick takes the next healthy, untried replica whose breaker admits it. It does not look at load or prefixes. A `Lease` names the rule that chose it.
2. `cmd/ullm-router`: a new `--policy` flag, `prefix` by default. The metric `routing_decisions_total` and the C2 `router.decision` event count `round-robin` picks.
3. `scripts/routed.sh`: it starts the two replicas, waits for each `/health`, then starts the router on the session port.
4. `bench.target.ready`: a target is ready only when `GET /v1/models` answers 200. The router answers `/health` before its replicas are healthy.
5. `bench.make_workload_bc`: it also writes `b-multi.json`. That is 256 requests over 8 system prompts of about 3,000 tokens, 32 each, in a seeded order.
6. `bench.routing`: it writes `routing.md` for a session. Each row gives the share of prompt tokens from the cache, and the TTFT p50 and p99.
7. `make bench-routing`: two paired sessions, B and the 8-prompt variant. Round-robin is the baseline, with its twin. Prefix-aware routing is the engine.

## What you get at the end

- `bench/results/m5/b` and `bench/results/m5/b-multi`, each with `summary.md` and `routing.md`.
- A claims row for each result, and decision 0054.
- Tests: round-robin order, skips and breaker in `pool_test.go`. The `--policy` flag in `main_test.go`. `routed.sh` behind the router with fake replicas. `ready` waits for `/v1/models`. The `routing.md` table.

What you do not get yet: three replicas, and workload D through the router. Both need more memory than this Mac has for the models in use.

## Where this puts the project

```
M5  T1 █  T2 █  T3 █  T4 █  T5 █  T6 █
```

After this slice, `/gate M5` can run.

## Choices the agent made

You can still change these before `/shiper`.

- Two replicas, from the measured 5.8 GiB peak.
- Concurrency 4, the low end of B's 4 to 8 (B2). At 8, two capped replicas peaked at 12.5 GB.
- Each replica runs at `--max-model-len 8192 --kv-pool-gib 2.1875`. You chose to add `--max-model-len` to `ullm serve`. A pool must hold one request of the model's full 40,960 tokens, 4.375 GiB. Without the flag the pool could not shrink.
- The 8-prompt variant assigns prompts in a seeded random order. A cyclic order would give round-robin a perfect hit rate by chance.
- Hit rate is the share of prompt tokens that the engine reports as cached. It is the measure that `turns.md` uses.
- `PrefixSlack` stays at 4. The benchmark measures it and does not tune it.

## What can go wrong

- Each chunk starts a new stack, so each chunk starts with cold caches. The benchmark measures this cold start, not a long-lived fleet.
- Swap growth makes a session invalid. Then the summary says so, and none of its timings is a claim. You decided that its cache shares, which are counts, can still be claimed, as claim 55 does with footprints.

## Words

| Word | Meaning |
|---|---|
| hit rate | The share of prompt tokens that the engine took from its prefix cache. |
| routed stack | Two `ullm serve` replicas and the router, started as one process group. |

## Learn from this slice

A benchmark must be able to show a difference. With one shared prompt, every replica caches it once, so the routing rule cannot change the hit rate.

A synthetic workload can favour one side by accident. A cyclic order of 8 prompts over 2 replicas puts each prompt on one replica under round-robin.

Test yourself: why does prefix-aware routing send more load to one replica on workload B?

<details>
<summary>Answer</summary>

Every request shares the first key, so the owner of that key takes each request. It stops only when it holds 4 more open requests than the other replica (`PrefixSlack`).

</details>

## Result

**DONE.** The proof is VERIFIED at `64b2452`. The review was NOT READY at `64b2452`. Each Critical and Required finding is fixed in a later commit without a design change. So the verdict is READY. `make ci` passed at `6331e3e`: the equivalence suite passed (21 tests), and the eval gate scored 20 of 20.

The results ([`bench/results/m5/`](../../bench/results/m5/)):

- **B, VALID** (claim 67). The cache share is 99.2% under both policies. Prefix-aware routing gives TTFT 0.764 [0.731, 0.809] of round-robin's. TTFT p50 is 215.5 against 281.0 ms, and p99 is 491.7 against 429.9 ms.
- **B over 8 prompts, DISCARDED** (claim 68). Swap grew 1,018.5 MB with the round-robin stack at 10.8 GB, and the twin's TPOT was off by 3.55%. You chose to claim its cache shares only. They are 70.3% under prefix-aware routing, and 45.3% and 43.1% under round-robin and its twin.

Changes against the plan:

- Concurrency 4, not 8, and a new `ullm serve --max-model-len`. You chose the flag after two replicas at the defaults swapped.
- On B, prefix-aware routing sends every request to one replica: `PrefixSlack` 4 is never reached at concurrency 4. The TTFT ratio is that one replica against round-robin's split, and claim 67 and the README now say so. The reviewer found the earlier wording false.
- `scripts/routed.sh` refuses a replica port that is already in use. Before the fix it used a stale server on that port as its replica. The reviewer found this.
- The `routing.md` test checks each cell against figures from `raw.jsonl`. The first version passed with an engine's row showing the baseline's figures.
- `main` took decision 0053 and claim 66 during this build. So this task has decision 0054 and claims 67 and 68.

Not proven:

- Which replica served each real-engine request: `raw.jsonl` does not record it. The one-replica split was shown with `--fake` replicas and follows from `Pool.Pick`.
- No TTFT on 8 prompts. It needs a session that does not swap: smaller pools, or a Mac with more memory.

Passes to later slices:

- `ullm serve --max-model-len` above the model's own exits with a traceback, after the weights load. A value under 1 gets argparse's error.
- The README's Limitations still say the router is a stub (lines "No router yet" and the repository table). This was stale before this task.

Read these yourself:

- `router/internal/routing/pool.go` `Pick`: the round-robin branch reads no load and records no prefix.
- `scripts/routed.sh`: the busy-port check, and `stop`, which waits for every child so the next chunk can bind the ports.
- `docs/CLAIMS.md` rows 67 and 68: the wording against `bench/results/m5/*/summary.md`.
