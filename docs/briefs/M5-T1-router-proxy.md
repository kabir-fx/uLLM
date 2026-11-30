# M5-T1: Router proxy, health checks and metrics

**State:** NOT DONE at `ba8e167`. Choose how the engine keepalive treats a hung engine, then the build continues.
**Decision record:** [0044](../decisions/0044-router-proxy-and-health.md) (the full design, for agents) · **Spec:** roadmap M5-T1 (R1, R2, R8, O3)

## The goal

`ullm-router` on port 8000 sends each OpenAI request to one of three engine replicas and streams the reply back. When a replica dies, new requests go to the other replicas. A reply from the dead replica ends with a clean error event.

## The problem

- `router/cmd/ullm-router` is a stub that exits 1. Nothing sits in front of the replicas.
- A retry is safe only before the client got the first byte (R1). After that, the router must end the reply with an error event.
- When a client leaves, the engine must stop the request. The engine aborts when its connection closes (decision 0011).
- The router binds 127.0.0.1 only (rule 13). Replica addresses are metric labels, never request IDs (rule 6).
- The task names a breaker-state panel, but the breaker comes in M5-T2. Decision 0029 puts panels only on metrics that exist.

## How it works

```
client ──▶ ullm-router :8000 ──▶ replica :8001 ┐
             │  proxy: pick, send, retry      ├─ ullm serve (real or --fake)
             │  health: GET /health every 2 s ├─ :8002
             │  /metrics, /health             └─ :8003
             ▼
         Prometheus (Docker) ──▶ Grafana panels
```

1. `internal/routing`: the `Pool` of replicas. Each replica has a health flag and an in-flight count. `Pool.Pick` gives the next healthy replica, round-robin.
2. `internal/health`: one loop for each replica. Three misses in a row set it down. One pass sets it up again.
3. `internal/proxy`: reads the body, sends it, and retries on a 503 or on a failure before the reply headers. Then it copies the reply and flushes each chunk.
4. `internal/metrics`: the router's counters, written in the Prometheus text format by hand. The gauges come from the `Pool`.
5. `cmd/ullm-router`: the flags, the host check, and the wiring.
6. `router/cmd/ullm-router/chaos_test.go`: three `ullm serve --fake` processes, a kill in the middle of a run, and a restart.

The agent measured the engine's body cap for Qwen3-0.6B: 5,963,776 bytes. The router's cap of 8 MiB is above it, so the engine still decides.

## What you get at the end

- `go run ./cmd/ullm-router` in `router/`, in front of `ullm serve` on ports 8001 to 8003.
- `curl 127.0.0.1:8000/metrics` shows requests, retries and errors for each replica.
- `make grafana` shows two new panels: "Router load per replica" and "Replica health".
- `make chaos` kills a replica during a run and checks every reply. CI runs it in the `router (Go)` job.
- Unit tests for `Pick`, the health state, the retry rule, the gap timeout and a client that leaves.

What you do not get yet:

- The circuit breaker, its panel, and least-load selection: M5-T2.
- Prefix-aware routing: M5-T3.
- One telemetry stream for all replicas, and `make up`: M5-T4.
- Tracing: M5-T5.

## Where this puts the project

```
M3  █████████   (gate not run)
M4  ███         (gate not run)
M5  ▓░░░░░
```

This slice opens M5-T2, which adds the breaker and least load inside `Pool.Pick`.

## What you approve

1. A small proxy of its own beat `httputil.ReverseProxy`. ReverseProxy cannot retry on a 503 or write an error event after a failure.
2. A failure before the reply headers gets a retry on another replica, except a header timeout. You chose this rule after the chaos test. The first rule gave 502 to requests that a killed replica held without headers. The engine stops a request when its connection closes, so a retry does not run it two times. A header timeout gets 502, because the replica is alive but slow.
3. A reply without streaming that takes more than 30 s fails with 502. R1 asks for 30 s to the first byte. The engine sends the headers of such a reply only at the end.
4. The router writes the metrics text by hand, with no Go dependency. `client_golang` is large for six series of counters and gauges.
5. The router adds the response header `X-Ullm-Replica`, so the chaos test knows which replica served each reply.
6. The chaos test is in Go, behind the build tag `chaos`. The `router (Go)` CI job gets uv and Python to start the fake replicas.

Open questions:

- **The breaker-state panel.** Recommended: move it to M5-T2, with the breaker, and edit the roadmap lines in this pull request. The other options are a panel on a constant "closed" value, or the breaker in this task.
- **Order against the gates.** Section 0 says the next Lane B step is `/gate M4` with G3. Recommended: build M5-T1 now, because no M5-T1 input waits on those gates.

## What can go wrong

- Between a crash and the third miss, a request can pick the dead replica. It pays one refused connection and a retry.
- The router holds each request body in memory until the reply starts, up to 8 MiB.
- With the engine alone on port 8000, Prometheus shows ports 8001 to 8003 as down.
- The chaos test depends on timing. On a slow CI runner, the kill can land between replies. So the test also requires one reply that the kill cut.

## Words

| Word | Meaning |
|---|---|
| replica | One `ullm serve` process behind the router. |
| committed reply | A reply whose status and headers the router already sent to the client. After that, no retry is possible. |
| miss | A health check that failed, timed out, or got a status other than 200. |
| error event | The SSE line `data: {"error": ...}` that ends a failed reply, with no `[DONE]`. |

## Learn from this slice

- A retry is safe only while the client saw nothing. After the first byte, the client must get a clear failure. Two half answers joined together are worse than one error.
- One writer for each piece of state keeps the Go code free of locks. The health loop writes the health flag, and the proxy only reads it.
- A health check and a real request fail in different ways. A replica can answer `/health` and still fail requests. That is why M5-T2 adds the breaker.

Test yourself: why does the router not retry a request after a header timeout?

<details><summary>Answer</summary>The replica is alive but slow. Another replica is likely as slow, and each try can cost 30 s before the client gets an answer.</details>

## Result
NOT DONE at `ba8e167`. `make ci` passed at `5c8da2a` and at `ba8e167`.

- The verifier said VERIFIED at `5c8da2a`. All 12 claims passed on the real router, the fake replicas, Prometheus and Grafana.
- The first review said NOT READY at `5c8da2a`, with two Required findings. The first: a reply that waits in a replica queue for 30 s got `upstream_error`. The second: the 0044 row in the decisions index named the wrong retry rule.
- The agent fixed both, and six smaller findings, with a failing test before each fix.
- For the first finding, you chose a `: keepalive` comment from `ullm serve` every 10 s. This changes C1, so Lane A must look at the pull request.
- The re-check said NOT READY at `ba8e167`. The keepalive comes from the event loop, so a hung engine thread now holds a stream open forever. Before the fix, the 30 s gap cut such a stream. This needs your decision.

Changes against the plan:

- You changed the retry rule after the first chaos run.
- The chaos test is at `router/cmd/ullm-router/chaos_test.go`.

Not proven: the 30 s timeouts at their real values. Tests prove them with short values.

Read these yourself:

- `src/ullm/server/app.py:342`: when the keepalive is sent.
- `router/internal/proxy/proxy.go:100`: the retry rule.
- `router/cmd/ullm-router/chaos_test.go:273`: how each reply is put in a class at the kill.
