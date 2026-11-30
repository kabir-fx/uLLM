# M5-T2: Router circuit breaker and least-load selection

**State:** DONE at `72bf637`. VERIFIED at `8a1e00e` and READY at `858e6fb`, both covering the fixes through `72bf637`, with 5 agent runs. Next: `/ship`.
**Decision record:** [0046](../decisions/0046-router-breaker-and-least-load.md) (the full design, for agents) · **Spec:** roadmap M5-T2 (R3, R4, O3)

## The goal

The router stops sending requests to a replica that passes its health checks but fails real requests. It also sends each request to the replica with the fewest open requests.

## The problem

- Health checks find a dead process only. An engine thread that is stuck keeps `/health` at 200 (decision 0045, item 15).
- The engine can fail each request with 503 `engine_unavailable`, or end a stream without `[DONE]`. The router sees a clean reply today.
- `Pick` goes round-robin. It does not know that one replica holds 10 open requests and another holds none.
- The half-open state lets one trial request through. So the choice of a replica and the claim of the trial must happen in one call.
- Grafana has no panel for the breaker. Decision 0029 puts panels only on metrics that exist.

## How it works

```
proxy ── Pick(tried) ──▶ Pool ── least load, healthy, breaker admits ──▶ Lease
  │                                                                     │
  └── send, stream, classify ── lease.Done(Succeeded | Failed | NoVerdict)
                                   │
                         breaker: closed ─5 failures─▶ open ─10 s─▶ half-open
                                    ▲                                 │
                                    └──── trial succeeds ─────────────┘
```

1. `internal/routing`: `Pick` now gives a `Lease`. The lease counts the request as open on its replica. `Done` gives the result to the replica's breaker and ends the count.
2. `internal/routing`: each `Replica` has a breaker behind a mutex. It follows R3 exactly: 5 failures in a row, a cool-down of 10 s, one trial.
3. `internal/routing`: `Pick` takes the healthy replica with the fewest open requests. Equal replicas take turns.
4. `internal/proxy`: it gives each attempt one result. A failure is a broken connection, a timeout, a status of 500 or more, or a stream without `[DONE]`. A busy 503 `queue_full` and a client that left give no result.
5. `internal/metrics`: the new gauge `ullm_router_breaker_state{replica}`, with 0 closed, 1 half-open, 2 open.
6. `deploy/grafana/dashboards/ullm.json`: the new panel "Breaker state".

The agent read the engine's error codes in `server/app.py`. Code `queue_full` means busy, and `engine_unavailable` means that the engine failed. Contract C1 sends `[DONE]` only after a complete reply.

## What you get at the end

- `curl 127.0.0.1:8000/health` shows the breaker state of each replica.
- `make grafana` shows the new panel "Breaker state".
- Unit tests for each breaker transition on a fake clock, and for least load.
- Proxy tests for each result: success, failure, and no result.
- A router test with a replica that passes `/health` but answers 500. Its traffic stops after 5 failures. It gets one trial after the cool-down.
- `make chaos` still passes, with a short cool-down.

What you do not get yet:

- Prefix-aware routing: M5-T3.
- A round-robin option for the routing benchmark: M5-T6.

## Where this puts the project

```
M5  █▓░░░░
```

This slice opens M5-T3, which puts prefix-aware routing in front of least load.

## What you approve

1. `Pick` returns a `Lease` with one `Done` call. This changes the interface that decision 0045 kept for M5-T2. The other option was a `Report` call next to `Begin`. A caller that forgets `Report` keeps a trial open forever.
2. The breaker lives in `internal/routing`, next to the health flag. The other option was a breaker in the proxy. Then two packages decide which replica can take a request.
3. The breaker counts a status of 500 or more as a failure, and a stream without `[DONE]` too. A busy 503 `queue_full` does not count. Without the status codes, a replica that fails every request never trips the breaker.
4. The gauge holds one number per replica: 0, 1 or 2. One series for each state costs three times the series.
5. The `round-robin` decision series goes away, because no rule picks that way now. Every pick counts as `least-load`.
6. The values 5 and 10 s are constants in the binary, with no CLI flag.

Open questions:

- **A round-robin option.** M5-T6 compares prefix-aware routing against round-robin. Recommended: add the option in M5-T6, with its benchmark. The other option is a `--policy` flag now.
- **Decision number.** Lane A can take 0046 first. Recommended: keep 0046 and renumber at merge if needed, as M5-T1 did.

## What can go wrong

- A request that makes the engine answer 500 every time can open the breaker for all clients after 5 tries. The router is local, and has no keys until R9.
- An open breaker keeps its replica out for at least 10 s, even when health checks pass.
- A trial that streams a long reply keeps its replica out until the reply ends.
- The gauge shows open until a request arrives after the cool-down.
- Least load counts only the router's own open requests. A client that calls a replica directly is not seen.

## Words

| Word | Meaning |
|---|---|
| circuit breaker | A switch for each replica that stops traffic after repeated failures, then tests it with one request. |
| lease | The value that `Pick` gives for one attempt. Its `Done` call ends the attempt. |
| trial | The one request that a half-open breaker lets through. |
| `NoVerdict` | The result of an attempt that tells nothing about the health of the replica. |

## Learn from this slice

A health check and a breaker look at different things. The health check asks the process if it is alive. The breaker watches what real requests get. A stuck engine thread passes the first and fails the second.

The half-open state needs a claim and a release in one place. If the claim and the result travel apart, a lost result keeps the replica out forever. The lease puts both in one value, and the caller has one call to make.

Least load with an atomic count is an estimate. Two requests that arrive together can both pick the same idle replica. That is acceptable, because the next request sees both.

**Test yourself:** a client sends a request to a half-open replica and then closes its connection. What must the breaker do, and why?

<details>
<summary>Answer</summary>

It must free the trial and stay half-open. The client left, so the request says nothing about the replica. If the breaker kept the trial, the replica would stay out until the router restarts. If it closed, a broken replica would get full traffic again.

</details>

## Result

DONE at `72bf637`. `make ci` passed at `72bf637`. The chaos test cut 4 replies, with 5 retries.

- The verifier said VERIFIED at `8a1e00e` for 8 of 9 claims. It ran the built router with fake replicas, and `make chaos`. A replica that answers 500 got 5 requests and then none. One trial went through after 10 s. The 9th claim, the Grafana panel, needed Docker. You let me start it.
- A second verifier ran the panel in Grafana and said NOT VERIFIED. It drew every state as one green band named "-∞+", because Grafana 12.3 ignores value mappings in the thresholds color mode. It is fixed now, with a test, and a browser screenshot shows closed, then open.
- The review said NOT READY at `8a1e00e`:
  - `GET /v1/models` and every 4xx reset the failure count. So a replica that failed every chat request never tripped while something polled `/v1/models`. A `/v1/models` trial also closed a half-open breaker. You chose: only a chat reply under 400 is a success. A 4xx and every `/v1/models` reply give no verdict.
  - A client that left during a 503 body was counted as a failure.
  - A 503 body that stalled held the trial forever. The router now reads that body under the gap timer.
- The scoped re-check said all four fixes hold on the real binary. Each new test fails on the old code. Its one Required finding, a stale comment, is fixed. READY at `858e6fb`, covering `9bbc210`.

Changes against the plan:

- Decision 0046 item 4 is amended: only `POST /v1/chat/completions` gives a verdict, and a 4xx gives none.
- A non-streamed reply that takes longer than 30 s now counts as a failure. You chose to keep it so, and it is recorded in 0046's Consequences.
- Ties take turns among the candidates, not among all replicas, so idle replicas share evenly when one is down.

Not proven: the 4xx rule against the real MLX engine. The re-check read in `server/app.py` that the engine answers 4xx before its engine thread. The half-open state was seen in `/metrics` and `/health`, but not in the Grafana panel.

Passes to later slices: M5-T6 adds the round-robin option with its benchmark. The 30 s header timeout on non-streamed replies is decision 0045's.

Read these yourself:

- `router/internal/routing/pool.go:68`: `admit` and `report`, the breaker's transitions under its mutex.
- `router/internal/proxy/proxy.go:104`: `attempt`, which outcome each reply gives, and the deferred override for paths other than chat.
- `router/internal/proxy/proxy.go:199`: the end of `stream`, the `[DONE]` check and the 4xx rule.
