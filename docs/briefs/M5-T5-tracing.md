# M5-T5: Tracing across Go and Python

**State:** in build. You chose the official OpenTelemetry SDKs as best practice, and you started Docker.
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

1. The official OpenTelemetry SDKs in Go and Python. Our own exporter lost because we would own the wire format, batching, and retries. The cost is the router's first Go modules: 4 direct and 18 indirect. Python gets 13 new packages.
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
