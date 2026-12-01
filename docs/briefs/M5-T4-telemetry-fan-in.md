# M5-T4: Router telemetry fan-in, replicas panel, decision feed, `make up`

**State:** in build. You approved the design and both recommended answers.
**Decision record:** [0050](../decisions/0050-router-telemetry-fan-in.md) (the full design, for agents) · **Spec:** roadmap M5-T4 (R6, T6)

## The goal

You run `make up` and open one terminal page. The page shows every replica, each routing decision, and the engine panels of the replica you select.

## The problem

- Each `ullm serve` has its own `/telemetry/stream`. The terminal reads one stream, so it sees one engine only.
- The router makes routing decisions and keeps health and breaker state. No stream carries them to the terminal.
- All replicas call themselves `r1`, and their request ids collide. The router must keep the replicas apart.
- C2 has no event for a replica's health or breaker. A new event changes the contract, so Lane A must see the pull request (roadmap 3.5).
- The request path must never wait for telemetry (rule 5).
- `make up` is a placeholder that exits 2.

## How it works

```
 replica 8001 ─SSE─┐  reader ─┐
 replica 8002 ─SSE─┤  reader ─┤  frames         ┌─ reader queue (64) ─▶ terminal tab
 replica 8003 ─SSE─┘  reader ─┼──────▶  HUB  ───┤
 proxy ── Decided() ──────────┘ (1,024)  │      └─ reader queue (64) ─▶ curl
 Pool getters ◀──── every 1000/15 ms ────┘
```

1. `router/internal/telemetry`, readers: one goroutine per replica reads its stream. When the stream ends or sends bad data, the reader connects again after 1 s.
2. `router/internal/telemetry`, hub: one goroutine owns all state, so the package has no lock. It keeps each replica's newest `hello` and `kv.snapshot` for new readers.
3. The hub writes the replica address into each frame's `replica` field. It numbers frames per reader and per replica. So a dropped frame shows as a gap for that replica.
4. The hub sends a `router.replica` event when a replica's health, open requests, or breaker change. It reads these values from the pool 15 times a second.
5. `internal/proxy`: after each pick, the proxy calls `Decided`. The call never blocks. When the queue is full, the hub drops the decision and counts it.
6. A slow reader loses its oldest frames. If a lost frame held a `hello`, the hub sends that `hello` again.
7. `terminal/src/fleet.ts`: `FleetStore` keeps one `TelemetryStore` per replica. It also keeps the replica rows and the decision feed.
8. Two new panels: **replicas** (click a row to select it) and **routing** (the newest decisions first). They show only when router frames arrive. So a single engine and the recorded runs look the same as before.
9. `scripts/up.sh`: three fake replicas on 8001 to 8003, the router on 8000, `bench.control` on 8090, and the terminal on 5173.

Two design agents worked apart from each other with different constraints. Both came to the same shape. It has one owner goroutine, a new event, address tags, and one store per replica.

## What you get at the end

- `make up`, then open the URL it prints. The launcher sends load through the router. You see three replicas, their decisions, and the panels of the replica you click.
- `curl -N 127.0.0.1:8000/telemetry/stream` shows frames from each replica and from `router`.
- Go tests with the race detector. They cover the tag, the numbers, and the `hello` for a new reader. They cover the drop of the oldest frame. They also cover the reconnect after a restart, bad frames, and a full decision queue.
- A contract test: the router writes frames to a committed file. A pytest checks each line against C2.
- Vitest tests for `FleetStore` and the two panels.

What you do not get yet:

- A link from a decision to the engine's request row. That needs an engine change in Lane A.
- A recording or hosted replay of the router's stream: M7-T3.
- Traces across Go and Python: M5-T5.

## Where this puts the project

```
M5  ███▓░░
```

This slice opens M5-T5 (traces) and M5-T6 (the routing benchmark).

## What you approve

1. One new C2 event, `router.replica`, sent on a change. The other option was that the terminal reads the router's `/health`. That adds a second request path, and a recording cannot replay it.
2. On the router's stream, `Frame.replica` is the replica address, and `router` for the router's own frames. The engine's name stays inside its `hello`.
3. The router numbers frames again, per reader and per replica. It does not pass through the replica's numbers, because those start at 0 again after a restart.
4. The hub reads pool state 15 times a second. It does not add hooks inside `Pick` and the breaker. A breaker change shorter than about 66 ms will not show.
5. The engine panels show one selected replica. They do not add the replicas together.
6. A decision's `rid` is the router's own `q<N>`. It does not match the engine's request id.
7. The router gets CORS for the two terminal origins, so the playground works through the router.

Open questions:

- **What `make up` starts.** Recommended: three `--fake` replicas, the router, `bench.control` and the terminal dev server. `UP_SERVE=` with real model flags runs the real model. The other option is replicas and router only.
- **Decision number.** Lane A's open branch holds a `0048`, which becomes `0049` when it merges. Recommended: this slice takes `0050`.

## What can go wrong

- A slow browser tab loses frames. You see a count of missed frames for that replica. A repaired `hello` resets that count. `ullm_router_telemetry_dropped_total` keeps the total.
- A lost frame's other events are gone for good. A lost `hello`, `kv.snapshot` or `router.replica` is sent again at the next tick.
- The times of two replicas do not line up. Each panel reads one clock only.
- Three real models share one GPU. Without a lower `--kv-pool-gib` in `UP_SERVE`, memory can run out.
- A decision queue that fills drops decisions. `ullm_router_telemetry_dropped_total` counts them.

## Words

| Word | Meaning |
|---|---|
| fan-in | The router reads many replica streams and sends one stream. |
| hub | The one goroutine that owns the fan-in state. |
| tag | The value of a frame's `replica` field on the router's stream. |
| reader | One open connection to the router's `/telemetry/stream`. |
| `FleetStore` | The terminal store that holds one `TelemetryStore` per replica. |

## Learn from this slice

One owner for shared state removes the lock. The readers and the proxy only send to the hub. Only the hub changes caches, numbers, and queues.

A new reader needs the state, not only the changes. The engine sends its `hello` once per connection. So the router keeps the newest `hello` and gives it to each new reader first.

Numbers per replica make a gap mean one thing. A gap is a frame that this reader lost from that replica.

**Test yourself:** replica 8002 restarts while your tab is open. What does your tab receive, and what does `FleetStore` do?

<details>
<summary>Answer</summary>

The reader for 8002 loses its connection and connects again after 1 s. The new connection starts with a `hello`, and the hub sends it on, tagged `127.0.0.1:8002`. `FleetStore` gives it to the store for 8002, and that store resets. The other replicas do not change.

</details>

## Result

DONE at `77cfa28`. `make ci` passed at `77cfa28`. The chaos test passed, and the eval gate scored 20 of 20.

- The verifier said VERIFIED at `77cfa28` for 9 claims. It ran `make up` and the router binary in front of `ullm serve --fake` replicas and stub replicas:
  - 13 frames from the merged stream all passed `Frame.model_validate_json`. Every tag's `seq` ran from 0 with no gap. Every replica's first frame was its `hello`.
  - Turn 2 of 4 of 4 conversations went by `prefix` with 2 matched messages. A refused first replica gave two decisions with one `rid`, the second with `retry` true.
  - A killed replica showed `healthy: false` 4.9 s after the kill. Restarted, it showed `healthy: true` and a new `hello` on the same stream.
  - Stubs that sent `"events": null`, no `events`, or an endless `data:` line were cut 27 times each in 25 s. The stream stayed open, and the router's memory grew by 256 KB.
  - In the browser, the replicas and routing panels showed. A replica click moved the engine panels. A picked request did not follow a switch to another replica.
  - With the proxy's `Decided` call removed, the decision check failed.
- The first verifier at `136650f` hung while driving the browser and gave no verdict. Its logs are not counted.
- The review said NOT READY at `136650f`:
  - The stream test failed whenever a replica listened on 8001. It now uses an address that refuses connections.
  - 0050 and this brief said only a lost `hello` is repaired. They now name the snapshot and the router's replica state as well.
- Fixed from the optional findings: a frame with no `events` list ends its connection. So does a frame over 4 MiB in total. The 30 s gap has tests. A picked request stays on its replica. `up.sh` removes its build directory when the build fails and warns when a replica stays down. One aria fix, and one metric help text fix.
- `make ci` then failed the chaos test 3 times in 20. Concurrent picks gave the fixed victim 5 of 12 streams, and 5 cuts opened its breaker before the burst. The victim is now the replica with the fewest streams. The assertions are the same. It passed 15 of 15 and then 12 of 12.
- A scoped re-check said READY at `77cfa28`: all 9 fixes hold, and each new test fails under its mutation.

Changes against the plan:

- `FleetStore` holds the picked request with its replica (`pick`, `picked`).
- `upstreamGap` is a variable that tests shorten, passed to each reader at `Start`.

Not proven:

- The repair of a lost `hello`, snapshot or replica state over a real slow reader. Unit tests cover it, but the verifier dropped no frames.
- The header changing with the selected replica. Every replica says `r1`, so it reads the same.
- The CORS origin `http://localhost:5173`. Only `127.0.0.1:5173` was exercised.
- Behaviour with the real MLX engine.

Agent runs: 7 (2 design, 2 review, 2 verifier, 1 re-check).

Read these yourself:

- `router/internal/telemetry/hub.go:224`: `send`, the drop-oldest policy and what a dropped frame marks for repair.
- `router/internal/proxy/proxy.go:88`: one `rid` per request, shared by its retries.
- `router/cmd/ullm-router/chaos_test.go:256`: the victim choice, which must not weaken what the test proves.
