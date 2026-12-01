# 0050: Router telemetry fan-in, the replicas panel and decision feed, `make up`

**Status:** accepted · **Task:** M5-T4 (R6, T6) · **Changes C2:** one new event, `router.replica`, and the meaning of `Frame.replica` and `Frame.seq` on the router's stream (additive within v1; Lane A sees the pull request, roadmap 3.5)

## Context

- C2 (`telemetry/events.py`): a frame is `{v, replica, seq, t, dropped, events}`. `seq` counts frames on a connection; `t` is ms since the sending replica's epoch. Within v1 only new event types and new nullable fields are allowed. `router.decision {t, rid, replica, kind: prefix|least_load|round_robin, matched_messages, retry}` exists; nothing sends it.
- The engine's `Hub` (`telemetry/bus.py`) gives a new reader the cached `hello` and newest `kv.snapshot` first, then live frames; each reader's buffer is bounded and drops its oldest events, counted in `dropped`.
- Every `ullm serve` names itself `r1` (`core/engine.py:140`, no CLI flag) and its rids `r1-N` (`core/client.py:107`). Three replicas collide on both. The engine never uses `X-Request-Id` as a rid (`server/app.py:522`).
- The terminal's `TelemetryStore` (`terminal/src/store.ts`) holds one engine. It resets on a frame that starts with `hello` and counts `seq` gaps as missed frames.
- The router (0045, 0046, 0048): `routing.Pool` owns the replicas, their health flag, in-flight count and breaker, read through safe getters. `proxy` calls `Pool.Pick` once per attempt. The router has no CORS; the engine allows `http://127.0.0.1:5173` and `http://localhost:5173`.
- R6: subscribe to every replica's stream, merge into one `/telemetry/stream`, tag frames with the replica, drop the oldest under backpressure. T6: a replica list with health and load, and a feed of routing decisions (prefix hit, least-load, retry, breaker). Rule 5's spirit: the request path never waits on telemetry.

## Decision

1. **Package `router/internal/telemetry`**, standard library only. Three entry points:

   ```go
   // Start runs one reader per pool replica and one hub goroutine that owns every cache,
   // counter and reader queue. It never fails: an unreachable replica is retried each second.
   // Everything stops when ctx ends, and open streams end with it.
   func Start(ctx context.Context, pool *routing.Pool, client *http.Client, m *metrics.Router) *Fan

   // Decided records one pick. It never blocks: a full queue (1,024) drops the decision
   // and counts it. A nil *Fan does nothing, so the proxy's tests need no fan.
   func (f *Fan) Decided(d Decision)

   type Decision struct {
       Rid      string           // the router's own id for the request, "q<N>", the same on every attempt
       Replica  *routing.Replica
       ByPrefix bool
       Matched  int              // messages matched by the prefix rule; 0 for least load
       Retry    bool             // not the request's first attempt
   }

   // ServeHTTP serves GET /telemetry/stream: SSE, one C2 frame per data line, a ": keepalive"
   // comment after 10 s of silence. 500 when the writer cannot flush.
   func (f *Fan) ServeHTTP(w http.ResponseWriter, r *http.Request)
   ```

2. **Upstream.** One goroutine per replica reads `GET http://<addr>/telemetry/stream` and decodes only the frame's envelope; `events` stays `[]json.RawMessage`, and only each event's `type` is read, to find `hello` and `kv.snapshot`. A frame that is not JSON, has `v` other than 1, or a line over 4 MiB ends the connection; so does EOF. The reader retries after 1 s. A restarted replica sends `hello` first on its new connection.
3. **The hub** is the single owner (no mutex): it receives upstream frames, decisions, subscribe and leave on channels, and ticks every 1000/15 ms.
   - It caches each replica's newest `hello` and the newest `kv.snapshot` after it (as `Hub` does). A `hello` clears the cached snapshot.
   - On each tick it reads every replica's healthy flag, in-flight count and breaker from the pool, and emits a `router.replica` event for each replica whose values changed. With the queued decisions, they form one router frame.
4. **Tagging.** `Frame.replica` on the router's stream is the replica's address (`127.0.0.1:8001`), the key `/health`, `/metrics` and `router.decision.replica` already use. The engine's own name stays inside its `hello`. The router's frames have `replica: "router"`, which no address can equal (0045's flag check), and `t` in ms since the router started. Upstream `t`, `dropped` and events pass through unchanged.
5. **`seq` is per reader and per tag.** The hub numbers each tag's frames from 0 for each reader, as it queues them. A reader therefore sees contiguous numbers per replica, and a frame the router drops is a gap in that replica's numbers.
6. **Backpressure.** Each reader has a queue of 64 frames; the hub is its only sender. When it is full, the hub takes the oldest frame out itself, then queues the new one, and counts the dropped frame's events in `ullm_router_telemetry_dropped_total`. The hub notes what a dropped frame held and repairs it at the next tick: a lost `hello` is sent again with the cached snapshot after it, a lost `kv.snapshot` is sent again alone, and a lost `router.replica` sends every replica's current `router.replica`. A reader never misses a replica's reset, a KV grid, or a replica's state. A new reader first gets every cached `hello` and snapshot, then the current `router.replica` of every replica.
7. **New C2 event**, added to `events.py`, its schema and TypeScript types regenerated:

   ```python
   class RouterReplica(_Model):
       """A replica as the router sees it, sent when a value changes (from M5)."""

       type: Literal["router.replica"] = "router.replica"
       t: Ms
       replica: str  # its address
       healthy: bool
       in_flight: Count
       breaker: Literal["closed", "half_open", "open"]
   ```

   `router.decision` is sent as it is: `kind` is `prefix` or `least_load`; `round_robin` stays unsent until M5-T6. `rid` is the router's `q<N>`; it does not name the engine's request.
8. **Proxy and pool.** `Lease` gains `Matched int`, the number of the matched key plus one when `ByPrefix`. `proxy.New` takes a `proxy.Recorder` (`Decided(telemetry.Decision)`), the `*Fan` in the router and a recording fake in the proxy's tests, and calls it after each `Pick`, with one `q<N>` per incoming request; `GET /v1/models` is a pick too. The hub's clock is a field, so the contract test's frames are reproducible.
9. **Router HTTP.** `GET /telemetry/stream` behind `localOnly`. CORS for the two terminal origins on every route, with a preflight for `POST /v1/chat/completions`, so the terminal's playground works through the router as it does against one engine. `ullm_router_telemetry_dropped_total` counts decisions and events the fan-in dropped.
10. **Terminal.** `TelemetryStore` stays as it is. A new `FleetStore` (`terminal/src/fleet.ts`) takes every frame:
    - frames tagged other than `router` go to a `TelemetryStore` per tag, made on its first frame;
    - router frames fold into `replicas: Map<addr, ReplicaRow>` and `feed: Ring<FeedItem>` (200), where a feed item is a decision or a change of a replica's health or breaker, derived from successive `router.replica` events;
    - `selected` is a tag, by default the first with a `hello`.
    The existing panels show the selected replica's store. A new **replicas** panel lists every replica (address, health, breaker, router in-flight, the newest step's running and waiting, KV used); a click selects it. A new **routing** panel shows the feed, newest first. Both show only after a router frame arrives, so one engine and every recorded run look as before.
11. **`make up`** runs `scripts/up.sh`: three `ullm serve $UP_SERVE` on 8001 to 8003 (`UP_SERVE` defaults to `--fake`), the router on 8000, `bench.control` aimed at the router on 8090, and the terminal dev server on 5173. It prints the terminal URL and stops everything on Ctrl-C.
12. **Tests.**
    - `telemetry` (Go, `httptest` replicas, `-race`): frames are tagged and numbered per tag; a new reader gets cached `hello` and snapshot first; a slow reader loses its oldest frames as a gap, and a dropped `hello` is sent again; a replica that restarts reconnects and its new `hello` passes through; a malformed or `v: 2` frame reconnects; `Decided` never blocks with a full queue and counts the drop; a pool change gives one `router.replica`, no change gives none; ctx end ends open streams.
    - Contract: a Go test writes the frames of one scripted run to `router/internal/telemetry/testdata/frames.jsonl` and fails when they differ from the committed file; a pytest validates every line with `Frame.model_validate_json`.
    - `proxy`: a request's attempts share one rid, the retry flag and `Matched` are right.
    - Terminal (Vitest): `FleetStore` routes by tag, keeps replica stores apart, derives breaker and health changes, selects the first replica; the two panels render from a store.

## Alternatives considered

- **Hooks in `Pick` and `report` that send replica state when it changes**: exact, no sampling. Lost: the pool would know about telemetry, and the breaker's lock would send on a channel. Sampling at 15 Hz misses only flips shorter than about 66 ms.
- **Decided, seq and drops tracked per reader with a lock on a shared struct**: fewer goroutines. Lost: split ownership; the hub as single owner needs no lock.
- **The terminal polls the router's `/health`** for the replica list: no contract change. Lost: a second origin and request path, and nothing for a recording to replay.
- **Pass upstream `seq` through, numbering per connection**: no renumbering. Lost: a replica restart restarts its `seq`, and three replicas' numbers interleave.
- **An `ullm serve --replica` flag** so rids differ: the tag already keeps replicas apart, and `cli.py` is Lane A's.
- **An injected `Source` and clock** for socket-free tests: `httptest` servers are cheap and test the real SSE reader.
- **Aggregate the engine panels across replicas**: one step chart per engine is what the chart means.

## Consequences

- A decision's rid does not join the engine's request rows; joining needs the engine to adopt a router id (Lane A).
- Times are not aligned across replicas or with the router. Each panel reads one source's clock.
- A recording of the router's stream would fail `ullm.telemetry.check`, which expects one replica. Nothing records it in this task.
- A dropped frame loses its other events for good; only `hello`, `kv.snapshot` and `router.replica` are repaired.
- A repaired `hello` resets that replica's store in the terminal, which zeroes its missed-frame count; `ullm_router_telemetry_dropped_total` keeps the total.
- Three real replicas share one GPU and its memory; `UP_SERVE` must lower `--kv-pool-gib` for the real model.
