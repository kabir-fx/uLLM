# M5-T5: Tracing across Go and Python

**State:** DONE at `79c1222`. You run `/shiper` next.
**Decision record:** [0051](../decisions/0051-tracing-across-go-and-python.md) (the full design, for agents) · **Spec:** roadmap M5-T5 (O4)

## The goal

You open Jaeger and see one trace for each request. The trace shows the time in the router, in the queue, in prefill, and in decode.

## The problem

- The router and the engine make no spans. Nothing sends a trace anywhere.
- The server reads `traceparent` and puts it on the ticket. After that, nothing reads it.
- The engine thread must not wait for tracing or the network (rule 5). Only the engine thread touches engine state (rule 2).
- The router uses the Go standard library only (decision 0045). This slice adds its first modules. Each new dependency needs a reason (rule 12).
- Jaeger is not in `deploy/docker-compose.yml`.

## How it works

```
client ──traceparent──▶ router.request ─▶ router.forward ──traceparent──▶ api.request
                            (Go)              (Go)                         (API thread)
                                                                              │ Submit.trace
                                                                              ▼
                                                                       engine thread
                                                                              │ Finished.phases
                                                                              ▼
                                         queue.wait ─ engine.prefill ─ engine.decode
                                              (made on the API thread, after the fact)

router SDK ──OTLP──▶ Jaeger :4318 ◀──OTLP── server SDK
```

1. `router/cmd/ullm-router`: builds the OpenTelemetry tracer provider from `-otlp-endpoint`. The SDK sends spans in batches from its own goroutine.
2. `internal/proxy`: makes `router.request` for each request and `router.forward` for each attempt. The replica gets the attempt's span as its parent.
3. `ullm serve --otlp-endpoint`: builds the Python tracer provider. The SDK sends spans in batches from its own thread.
4. `server/app.py`: makes `api.request` and puts its `traceparent` on the ticket.
5. `core`: `Finished` gets `phases`, four times that `Request` keeps now. The engine thread makes no spans.
6. The reply reads `phases` and makes `queue.wait`, `engine.prefill` and `engine.decode` with their real start and end times.
7. `deploy/docker-compose.yml`: Jaeger, with its UI on `127.0.0.1:16686`.

## What you get at the end

- You start Jaeger with the compose file. Then you run the router and replicas with `--otlp-endpoint http://127.0.0.1:4318`. You see each request as one trace at `http://127.0.0.1:16686`.
- A Go test runs a real `ullm serve --fake` behind the router. It sends a streamed and a plain request, and it checks one connected trace for each. This is the O4 proof, and CI runs it.
- Unit tests check the span tree, the phase times, retries, a bad `traceparent`, and a client that leaves.

What you do not get yet: traces for the real MLX engine behind the router. M5-T6 runs the real engine behind the router.

## Where this puts the project

```
M5  █ █ █ █ ▓ ░
```

The next slice is M5-T6, the routing benchmark. Then `/gate M5` can check "one connected trace per request".

## What you approve

You chose item 1. Items 2 to 4 stand unless you object before `/shiper`.

1. The official OpenTelemetry SDKs in Go and Python. Our own exporter lost because we would own the wire format, batching, and retries. The cost is the router's first Go modules. Python gets 12 new packages.
2. The engine thread makes no spans. It sends four times back on `Finished`. The API thread makes the spans. A span on the engine thread lost to rules 2 and 5.
3. A preempted request keeps one span per phase, with a `preemptions` count. One span per admission lost because it needs more state in `Request`.
4. The tracer is passed in, never global. So tests in one process do not share tracing state.

## What can go wrong

- When a process dies, its unsent spans are lost.
- The router and the engine use different clocks. The agent did not measure the error between them.
- Under heavy load, the SDK can drop spans. It writes a log line, but no metric counts the drops.

## Words

| Word | Meaning |
|---|---|
| span | One timed operation with a name, a start, an end, and a parent span. |
| trace | All spans that share one trace id. |
| `traceparent` | The W3C header that carries the trace id, the parent span id, and the sampled flag. |
| OTLP | The OpenTelemetry wire protocol. Jaeger reads it on port 4318. |

## Learn from this slice

A trace crosses a process boundary only through a header. Each hop makes its own span and sends its own span id on. So the receiver's span becomes a child of the sender's span.

A span does not need to be made at the time it describes. The engine keeps times, and the API thread turns them into spans later. This keeps the hot loop free of tracing work.

<details><summary>Test yourself: a request is retried on a second replica. How many `api.request` spans does its trace have, and why?</summary>

Two. Each attempt is a `router.forward` span. Each replica makes an `api.request` span under the `router.forward` that called it.

</details>

## Result

DONE at `79c1222`. `make ci` passed at `79c1222`. The chaos test and the connected-trace test passed, and the eval gate scored 20 of 20.

- The verifier said VERIFIED at `9a1577b` for 10 claims. It ran `ullm serve --fake`, the router binary and Jaeger 2.23.0:
  - 6 requests, 3 streamed and 3 not, each gave one trace of 6 spans in Jaeger. Each parent was as planned.
  - `engine.decode` `tokens` equalled the reply's `completion_tokens` every time.
  - The server TTFT was 2.6 to 2.8 ms. The client TTFT was 3.9 to 5.6 ms.
  - A retry gave two `router.forward` spans under one `router.request`. A missing or bad header gave a new trace.
  - A client that left gave an `api.request` with status error and no phase spans.
  - With the `traceparent` injection removed, `make tracing` failed. With the line back, it passed.
- The review said NOT READY at `9a1577b`. Two reviewers found these Required problems:
  - govulncheck flagged `golang.org/x/net` v0.59.0 and the go1.26.0 standard library. The router now pins x/net v0.62.0 and `toolchain go1.26.11`. govulncheck now finds nothing.
  - A CI comment said the router had no `go.sum`. The Go cache now keys on `router/go.sum`.
  - The router took an endpoint with a fragment, an empty query, or a user. Spans then went to `/`. The router now refuses these.
  - Three comments said a header passes "as it came". The propagators send it in canonical form. The comments now say so.
  - No test covered an engine failure. A new test does, and it fails when the error status is cleared.
- Fixed from the optional findings:
  - `ullm serve` checks `--otlp-endpoint` as the router does.
  - An export gives up after 5 s, so a hung collector held shutdown 5.5 s, not 10 s.
  - `api.request` is OK only after the last byte, and its `finish_reason` is the reply's.
  - The router drops a `tracestate` whose `traceparent` is invalid.
  - Two more checks: `Request.phases` raises before the end, and a test stops `core` from importing OpenTelemetry.
- These fixes change no design. Each finding's test or mutant failed before its fix and passes after. `make ci` at `79c1222` is the re-check.

Changes against the plan:

- `Phases` has a `preemptions` count and lives in `core/request.py`.
- The SDKs replace our own exporter, by your choice. No metric counts dropped spans.
- The chaos harness stops a replica through `uv` alone. A group signal reached the server twice, and 3 of 31 runs exited 130.

Not proven:

- Tracing with the real MLX engine behind the router.
- A client that leaves after `Finished` but before the last byte. uvicorn may not report it, so `api.request` can end OK.
- The clock skew between the router and the engine. The test checks only that the server TTFT fits in the client TTFT.

Agent runs: 3 (1 verifier, 2 reviewers).

Read these yourself:

- `src/ullm/server/app.py:393`: `api.request` turns OK only when the engine finished and the write returned.
- `router/internal/proxy/proxy.go:147`: the defer order. The span must read the verdict before `/v1/models` clears it.
- `src/ullm/server/tracing.py:39`: `unix_ns`. The phase spans are only as true as this offset.

