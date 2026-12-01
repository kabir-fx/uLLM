# 0052: Tracing across Go and Python

**Status:** accepted · **Task:** M5-T5 (O4) · **Changes C4:** none in meaning: `traceparent` is still propagated and carried on the ticket. The engine's `Finished` output gains the request's phase times (Lane A sees the pull request, roadmap 3.5)

## Context

- O4: OpenTelemetry in the router and the engine, Jaeger in compose. One trace per request, a span per phase: `router.request`, `router.forward`, `api.request`, `queue.wait`, `engine.prefill`, `engine.decode` (token count as an attribute). Never a span per token. `traceparent` carries the trace from Go into Python; the ticket carries it across threads. Proof: a test asserting one connected trace with the expected spans. G5: one connected trace per request.
- The router (0045) is standard library only: `router/go.mod` has no `require`, and its Prometheus text is written by hand (`internal/metrics`). `proxy.send` clones the client's headers, so a client's `traceparent` already reaches the replica unchanged.
- The server reads `traceparent` and puts it on `Submit.trace` (`server/app.py:220`, `core/engine.py:62`). Nothing reads it after that.
- `Request` (engine thread) already holds the phase times on the telemetry clock: `_arrived`, `_admitted` (first admission), `_first` (first token); the end is the `t` of `append`. `ReqFinished.timings` is derived from them. `Finished` carries only text, reason and usage.
- `TelemetryClock` (`telemetry/bus.py`) gives `epoch_unix_ms` for its `t = 0`, so a telemetry time converts to Unix nanoseconds on the API thread.
- Rules: 2 (only the engine thread touches engine state, no locks in `core`), 3 (`core` never imports `mlx`), 5 (never block the engine thread on telemetry or the network), 12 (justify each dependency), 13 (127.0.0.1).
- Python's `opentelemetry-exporter-otlp-proto-http` sends protobuf only. The Go SDK's `otlptracehttp` depends on `go.opentelemetry.io/proto/otlp`, which decodes it (resolved in a scratch module).

## Decision

1. **The official OpenTelemetry SDKs, injected, never global.** The author chose best practice over the router's standard-library-only rule (0045), so the router gets its first modules. Python: `opentelemetry-api`, `opentelemetry-sdk`, `opentelemetry-exporter-otlp-proto-http` 1.45.3: 12 new entries in `uv.lock`, `requests` among them; `opentelemetry-api` was locked already, through FastAPI, and moves from 1.45.2. Go: `go.opentelemetry.io/otel`, `otel/sdk`, `otel/trace` and `otlptracehttp` v1.47.0; the connected-trace test imports `go.opentelemetry.io/proto/otlp` v1.11.0 and `google.golang.org/protobuf` v1.36.12, which the exporter needs anyway; 16 more indirect modules, gRPC among them. Both export OTLP/HTTP protobuf through a `BatchSpanProcessor`, which exports on its own thread or goroutine. Propagation is `TraceContext` only, built explicitly, so no environment variable or global provider changes it.
2. **Spans for the engine's phases are made on the API thread, after the fact.** The engine thread does not create spans and does not import OpenTelemetry. `Finished` gains `phases: Phases`, four telemetry-clock times that `Request` already keeps:

   ```python
   @dataclass(frozen=True, slots=True)
   class Phases:
       arrived_ms: float
       admitted_ms: float  # first admission
       first_token_ms: float
       finished_ms: float
       preemptions: int
   ```

   `Phases` lives in `core/request.py`; `Request.phases` raises `IllegalTransition` before the request finishes.

   When the reply reads `Finished`, it records `queue.wait` [arrived, admitted], `engine.prefill` [admitted, first token] and `engine.decode` [first token, finished] with `tokens` = completion tokens, all children of `api.request`, through `start_span(..., start_time=ns)` and `end(end_time=ns)`. A telemetry time converts with `TelemetryClock.epoch_unix_ms`. A preempted request keeps these three spans; `engine.decode` gets `preemptions`. A `Failed` request gets no phase spans; its `api.request` ends with status error.
3. **`Submit.trace` carries the `api.request` span's `traceparent`**, not the raw header, so the ticket names the span the engine's phases belong to.
4. **Python.** `create_app(..., tracer: opentelemetry.trace.Tracer | None = None)`; `None` is a no-op tracer. `ullm/server/tracing.py` holds `RequestSpan` (`traceparent`, `submitted`, `finished`, `end`, which ends once), `unix_ns` (telemetry time to Unix ns, from an offset read from both clocks at start, since `epoch_unix_ms` is whole milliseconds) and `provider`. The sampler is `ParentBased(ALWAYS_ON)`, passed in, so `OTEL_TRACES_SAMPLER` does not change it. `ullm serve --otlp-endpoint URL` builds the `TracerProvider` (resource `service.name=ullm`, `service.instance.id=127.0.0.1:<port>`), passes its tracer to `create_app`, and shuts the provider down after the server stops, which flushes the batch. Tests use the SDK's `InMemorySpanExporter` with a `SimpleSpanProcessor`.
5. **Go.** `proxy.New` takes a `trace.Tracer`; `main` builds the provider from `-otlp-endpoint` (checked as an `http` or `https` base URL with no path or query: the exporter keeps its default endpoint for a URL it cannot read) (resource `service.name=ullm-router`, `service.instance.id=<listen address>`), or uses `noop.NewTracerProvider()` when the flag is empty, and shuts it down on exit. Tests use `tracetest.NewSpanRecorder`. With the no-op tracer, a span carries its remote parent's context, so the replica gets the client's `traceparent` unchanged, as now.
6. **The router's spans.** `router.request` for each proxied request, a child of the client's `traceparent` when it is valid, else a new root. `router.forward` for each attempt, with `replica`, `retry` and `status`. The outgoing `traceparent` names the attempt's `router.forward` span. A retried request therefore has two `router.forward` spans and, on the replicas, two `api.request` spans. With tracing off, a valid client header reaches the replica in canonical form, and an invalid `traceparent` passes as sent, as before. The router drops the client's `tracestate` before the propagator writes its own, so an invalid `traceparent` takes its `tracestate` with it (W3C trace context).
7. **`api.request`** is made for `POST /v1/chat/completions` only, with `rid`, `prompt_tokens`, `completion_tokens`, `cached_tokens` and `finish_reason`. It ends when the reply's last byte is sent, or when the client leaves (status error).
8. **Configuration.** `--otlp-endpoint` on both, default off (items 4 and 5). `deploy/docker-compose.yml` gains Jaeger v2, its UI on `127.0.0.1:16686` and OTLP/HTTP on `127.0.0.1:4318`, pinned by digest.
9. **Tests.**
   - Python: `Finished.phases` agrees with the `req.finished` event's timings on `FakeRunner`, preemption included; the app with an in-memory exporter gives `api.request` with three children, nested and ordered times, the client's trace id, and `Submit.trace` naming `api.request`; an aborted request gives only `api.request`, status error; an invalid `traceparent` starts a new trace.
   - Go (`tracetest`): the proxy sends a `traceparent` with the client's trace id whose parent is the attempt's `router.forward`; a retry makes two forwards under one `router.request`; with tracing off a valid header reaches the replica; an invalid `traceparent` sends no `tracestate`.
   - Connected trace (the O4 proof), Go, build tag `chaos`, `make tracing`, in `make ci-router`: one `ullm serve --fake --otlp-endpoint` and the router export to one `httptest` receiver, which decodes OTLP protobuf with `proto/otlp`. A client sends a streamed and a non-streamed request with its own `traceparent`. Each gives one trace: client span → `router.request` → `router.forward` → `api.request` → `queue.wait`, `engine.prefill`, `engine.decode`, every span with the client's trace id, `tokens` equal to the reply's `completion_tokens`, and the server's TTFT (`queue.wait` start to `engine.prefill` end) at most the client's.

## Alternatives considered

- **Our own OTLP/HTTP JSON exporter and `traceparent` code, about 150 lines a side**: no dependency, and the router stays standard library only. Lost: we would own spec compliance, batching, retries and the sampled flag, which the SDKs already get right; the author chose best practice.
- **Spans made on the engine thread**: exact per-step times. Lost: tracing code on the engine thread (rules 2 and 5), and `core` would need a tracer.
- **Spans built from the C2 telemetry bus** (`req.admitted`, `req.first_token`, `req.finished`): no change to `Finished`. Lost: the bus drops its oldest events under load, is absent when `create_app` gets `emit`, and couples tracing to C2.
- **One `engine.prefill` and `engine.decode` per admission** for a preempted request: more exact. Lost: `Request` would keep a list of intervals; a count on `engine.decode` shows that preemption happened.
- **Global providers** (`otel.SetTracerProvider`, `trace.set_tracer_provider`): less plumbing. Lost: tests in one process would share state, and an environment variable could change propagation.
- **`otelhttp` and FastAPI instrumentation** from opentelemetry-contrib: spans for free. Lost: more modules, and span names and boundaries O4 fixes would be theirs.

## Consequences

- With tracing off, a valid `traceparent` reaches the ticket in canonical form; an invalid one now reaches it as `None` (the no-op tracer has no context to inject). The engine reads `Submit.trace` nowhere.
- The chaos harness stops a replica by sending SIGINT to `uv` alone, which forwards it. Sent to the process group, the server got two and could exit 130 (3 of 31 runs); through `uv` alone, 0 of 30.
- The router is no longer standard library only. `go.sum` and `uv.lock` pin every module and package.
- The OpenTelemetry Go modules need `go 1.26.0`, so `router/go.mod` moves from `go 1.25`. It also pins `toolchain go1.26.11` and `golang.org/x/net` v0.62.0: govulncheck flagged go1.26.0's standard library and x/net v0.59.0, and reports nothing after. CI's `setup-go` reads the `toolchain` line.
- `ullm serve --otlp-endpoint` is checked as the router's is. Its exporter gives up after `GRACEFUL_SHUTDOWN_S` (5 s), retries included, so a collector that hangs held shutdown 5.5 s, measured once.
- `api.request` ends OK only after the reply's last byte is sent; its `finish_reason` is the reply's, so `tool_calls` where the engine said `stop`.
- A full batch queue drops spans; the SDKs log it and count nothing we export. No drop metric in this task.
- Spans of a process that dies are lost with its queue.
- Times cross two clocks: Go's wall clock and the engine's `epoch_unix_ms` plus a monotonic offset. The skew between them is not measured; the connected-trace test checks only that the server's TTFT fits inside the client's.
- `tracestate` passes through the propagator with the span context; this task adds no entry to it.
