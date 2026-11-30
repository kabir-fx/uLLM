# 0045: Router proxy, health checks and metrics, chaos-tested against fake replicas

**Status:** accepted (the author chose to move the breaker-state panel to M5-T2 and approved the rest; after the chaos test, the retry rule of item 4); items 2, 9 and 10 amended by [0046](0046-router-breaker-and-least-load.md) (`Pick` hands out a lease, `kind="least-load"`, the breaker in `/health`) · **Task:** M5-T1 (R1, R2, R8, O3)

## Context

- `router/` is a Go 1.25 module with a stub `cmd/ullm-router` that exits 1. CI's `router (Go)` job runs `make ci-router`: gofmt, vet, `go test -race`. No dependencies, so no `go.sum`.
- 6.7 asks for a separate Go process, standard library first. R1: forward OpenAI requests, stream SSE back flushing every chunk; connect timeout about 1 s, first byte about 30 s, chunk gap about 30 s, no total timeout; retry on another replica only before the first byte reached the client (connect failure or 503); after that a failure becomes an error event; a client that leaves cancels the upstream request. R2: `GET /health` about every 2 s, three misses mark a replica down, a pass brings it back. R8: O2's router metrics.
- Ports (5.5): router 8000, replicas 8001 to 8003. Rule 13: bind 127.0.0.1.
- The engine (`server/app.py`) already: answers `/health` with 200 and `Health` as JSON, 503 when not alive; streams SSE with headers sent at once, then a role chunk; ends a failed stream with `data: <ErrorResponse>` and no `[DONE]`; aborts a request when its client disconnects (decision 0011); refuses any `Host` but `127.0.0.1` and `localhost`, except `host.docker.internal` on `GET /metrics` (decision 0029).
- `ullm serve --fake` runs the real engine and server on `FakeRunner` (DEC-3). At `SIM_LATENCY` a decode step of one row takes 1.2 ms, so a reply of 2,000 tokens streams for a few seconds: long enough to be killed mid-stream.
- M5-T1 names a breaker-state panel, but the breaker is M5-T2 (R3). Decision 0029, item 5, put panels only on metrics that exist, because panels on guessed names drift.
- `rate_limited_total` belongs to R10 (M8).

## Decision

1. **A small streaming proxy, not `httputil.ReverseProxy`.** ReverseProxy commits to one backend per call, so a retry on a 503 needs a second proxy call from its `ErrorHandler`. A failure after the first byte panics with `http.ErrAbortHandler`, which cannot write an error event. The router's handler reads the body, sends it with `http.Client`, and copies the reply itself.
2. **Packages** (5.2's layout, M5-T1's part of it):
   - `internal/routing`: `Pool` of `Replica`s. A `Replica` holds its address, a health flag and an in-flight count, both atomics. `Pool.Pick(tried)` returns the next healthy replica not in `tried`, round-robin, or false. M5-T2 changes `Pick` for the breaker and least load, and nothing else.
   - `internal/health`: `Run(ctx, pool, interval, client)`, one goroutine per replica. It is the only writer of the health flag. A replica starts down, and the first check runs at once. Three misses in a row set it down, one pass sets it up. A miss is a transport error, a timeout of one interval, or a status other than 200.
   - `internal/proxy`: `New(pool, metrics, Timeouts) http.Handler` for `POST /v1/chat/completions` and `GET /v1/models`.
   - `internal/metrics`: counters, and the text exposition by hand. Gauges are read from the `Pool` at scrape time, so no state has two owners.
   - `cmd/ullm-router`: flags, the host check, the mux, the health loop.
3. **Request path.** Read the body, at most `MaxBody` bytes (8 MiB), else 400 in the engine's error shape. Measured: the engine's own cap for Qwen3-0.6B bf16 is 5,963,776 bytes (`max_body_bytes` at a context of 40,960), so the engine's cap stays the one that decides, and the router's only bounds its memory. Pick a replica. Send. On a failure that item 4 retries, or a 503, pick again among the healthy replicas not tried, and count a retry when one is left. Otherwise the reply is committed: status and headers go to the client, then each read of the body is written and flushed. With no healthy untried replica left and no 503 to send, the router answers 503 `no_replica` with `Retry-After`. When every replica answered 503, the last 503 goes to the client as it came.
4. **Every failure before the reply's headers retries, except their timeout** (the author's choice, after the chaos test). The first chaos run killed a replica holding 4 requests that had connected but had no headers, and the stricter rule first approved here (a dial error or a 503 only) gave them 502, against 6.7's "requests not yet streaming succeed elsewhere". A retry after a reset or an early EOF does not run a request twice: the engine aborts a request whose connection closes (decision 0011), and a dead engine finishes nothing. A header timeout means the replica is alive but slow, so the router answers 502 `upstream_error` and does not retry: each try would cost up to 30 s. A client that left is not retried.
5. **Timeouts:** `net.Dialer{Timeout: 1s}`, `Transport.ResponseHeaderTimeout: 30s`, and a gap timer of 30 s reset on every body read, which cancels the upstream request when it fires. No total timeout. The engine sends a streamed reply's headers at once. A non-streamed reply's headers come with the whole answer, so a non-streamed answer over 30 s fails with 502.
6. **Mid-stream failure.** When a committed SSE reply fails or the gap timer fires, the router writes `data: {"error": {"message": ..., "type": "server_error", "param": null, "code": "upstream_error"}}` and ends the reply, as the engine does for a failed request: no `[DONE]`. A JSON reply that fails mid-body is cut, since its status is already sent. Either way `upstream_errors_total` counts it.
7. **Client leaves:** the upstream request carries the client's request context, so its connection closes and the engine aborts the request (decision 0011).
8. **Response header `X-Ullm-Replica`:** the address that served the reply. The chaos test uses it to tell which requests the killed replica held. It names a 127.0.0.1 port, nothing more.
9. **Metrics** on the router's `GET /metrics`, prefix `ullm_router_`, no histograms yet:
   - `ullm_router_requests_total{replica}`: replies committed from that replica.
   - `ullm_router_routing_decisions_total{kind}`: `kind="round-robin"` only until M5-T2 and M5-T3.
   - `ullm_router_retries_total`: picks after the first for one request. `ullm_router_upstream_errors_total{replica}`: a refused dial, a failure before the reply, or a reply cut short. A client that leaves is not counted. `ullm_router_no_replica_total`: 503 `no_replica` answers.
   - Gauges from the `Pool`: `ullm_router_replica_healthy{replica}`, `ullm_router_in_flight{replica}`.
   - `breaker_state` comes with the breaker in M5-T2, and `rate_limited_total` with R10.
   The replica label is its address: three values, no request IDs (rule 6).
10. **Router's own routes:** `GET /health` gives 200 with each replica's address, health and in-flight count. `/telemetry/stream` is M5-T4.
11. **Host check**, as the engine's (decision 0029): `Host` must be `127.0.0.1` or `localhost`, with any port, except `host.docker.internal` on `GET /metrics`. Else 400. The router sends `Host: <replica address>` upstream.
12. **CLI:** `ullm-router [--port 8000] [--replica 127.0.0.1:8001 ...] [--health-interval 2s]`. With no `--replica`, the three of 5.5. No option binds another address (rule 13). A replica address must be `127.0.0.1:<port>` or `localhost:<port>`, else the router exits 2.
13. **Grafana.** Prometheus's job `ullm` scrapes `host.docker.internal` at 8000 to 8003. With the engine alone, 8001 to 8003 show down. With the router, 8000 is the router. New panels: "Router load per replica" (`ullm_router_in_flight` by `replica`) and "Replica health" (`ullm_router_replica_healthy`). A Go test reads `deploy/grafana/dashboards/ullm.json` and fails when it queries an `ullm_router_` name the router does not export. `tests/unit/test_dashboard.py` stops checking `ullm_router_` names, since the engine does not export them, and the Go test checks them instead.
14. **Chaos test:** `router/cmd/ullm-router/chaos_test.go`, build tag `chaos`, so `make check` only vets it. It starts three `uv run ullm serve --fake` processes on free ports, each in its own process group so SIGKILL reaches the server and not only `uv`, and the router's handler (`newHandler`) on a real listener. Health interval 200 ms. 12 clients stream requests of 2,000 tokens without pause. Once the clients hold 3 committed replies from one replica, the test kills its process group with SIGKILL and sends 6 fresh requests at once, so some pick it before it is marked down. It asserts:
    - each reply that the killed replica was streaming at the kill ends with the error event and no `[DONE]`;
    - every other reply, before and after the kill, ends with `[DONE]`;
    - `retries_total` grows after the kill, and the killed replica's `replica_healthy` goes to 0 within 3 intervals plus one;
    - after that, no more replies come from it;
    - started again on its port, it is healthy within 2 intervals and serves again.
    `make chaos` runs it. `make ci-router` runs it, and the `router (Go)` job gets `setup-uv` with Python, as `ci-core` has.

15. **Keepalive on streamed replies, tied to engine progress** (the author's choice, after review and two re-checks). A request waiting in a replica's queue sends its role chunk at once and then nothing until it is admitted. With the default `max_num_seqs` of 16 and `max_in_flight` of 64, up to 48 can wait, and the 30 s gap cut such a reply from a healthy replica as `upstream_error`. A review reproduction with one fake replica at `--max-num-seqs 1` showed it: 5 of 10 queued replies were cut. `ullm serve` now writes `: keepalive\n\n` after `ServeConfig.reply_keepalive_s` (10 s) with nothing to send, as `/telemetry/stream` does (decision 0023), until the request's first engine output. After it, the server writes one only when engine output arrives and nothing has been sent for `reply_keepalive_s`: the tool-call parser (decision 0044) holds a `<tool_call>` block back until it closes, so a long call sends nothing while the engine works. The first re-check showed that a keepalive on a timer for the whole reply comes from the event loop, so an engine thread stuck mid-reply held its client forever while `/health` stayed alive. A stuck engine produces no output, so it gets no keepalive, and the router's gap cuts it with the error event. An SSE comment carries no event, so OpenAI clients skip it. This changes C1, so the pull request asks Lane A to look (roadmap 3.5).

## Alternatives considered

- **`httputil.ReverseProxy`** with `ModifyResponse` and `ErrorHandler`: less code to copy a body. Lost: retry needs a re-entrant proxy call, and a mid-stream failure cannot write an error event (item 1).
- **A breaker-state panel now on a constant 0 ("closed")**: meets M5-T1's words. Lost: the panel would show a breaker that does not exist, against 0029's rule.
- **The breaker in M5-T1:** meets the words, and M5-T2 becomes least load only. Lost: it widens the task by R3.
- **`prometheus/client_golang`:** histograms and a tested exposition. Lost: a large first dependency for six series of counters and gauges. M5-T5 or a router histogram can add it, with its own justification.
- **Retry only on a dial error or a 503** (R1's parenthesis read strictly, first approved): fewer sends. Lost: a request a crashed replica had accepted, with no headers yet, fails with 502, against 6.7's chaos proof (item 4).
- **A keepalive for the whole reply** (item 15, first built): no preempted reply is cut. Lost: a stuck engine thread holds its client forever, since the keepalive comes from the event loop.
- **A keepalive only until the first output** (item 15, second built): a stuck engine is cut. Lost: a tool call that takes over 30 s to write is cut from a healthy replica, since the parser sends nothing until the call closes.
- **No gap timer before the first content event** (for item 15): no engine change. Lost: the router must parse SSE to tell content from the role chunk, and a replica that hangs before admission is never timed out.
- **No gap timer on SSE replies:** simplest. Lost: a replica that hangs mid-stream holds its client forever, against R1.
- **The chaos test in Python:** `ci-core` already has uv. Lost: the router would run as a binary the test drives from outside, and the Go job would not test the Go code's own failure path.

## Consequences

- A non-streamed reply that takes over 30 s fails with 502 (item 5). Clients that want long answers stream.
- Between a crash and the third miss, requests that pick the dead replica pay one refused dial and a retry, about a millisecond on 127.0.0.1. Requests the replica held without headers are sent again.
- The router holds each request body in memory until its reply is committed, up to `MaxBody`.
- Prometheus shows 3 down targets when the engine runs alone, and 1 when no router runs.
- A request that M3-T6 preempts after its first output and that waits more than 30 s to run again is cut with the error event (item 15).
- The breaker-state panel moves to M5-T2, and the roadmap's M5-T1 and M5-T2 lines change with this record.
