# 0046: Router circuit breaker and least-load selection

**Status:** accepted; item 4 amended after review (only chat replies give a verdict, a 4xx none, a 503 body read under the gap timer); items 1 and 5 amended by [0048](0048-router-prefix-aware-routing.md) · **Task:** M5-T2 (R3, R4, O3) · **Amends:** 0045 items 2 (the `Pick` interface), 9 (the `kind` label) and 10 (the router's `/health`)

## Context

- 0045 built `internal/routing.Pool.Pick(tried) (*Replica, bool)`: round-robin over healthy replicas not yet tried. The proxy calls `defer rep.Begin()()` around each attempt to keep the in-flight count. Item 2 said M5-T2 changes `Pick` "and nothing else".
- R3: per replica, closed → open after 5 consecutive failures → half-open after a cool-down of about 10 s, letting one trial through → closed on success, open again on failure. Health checks catch a dead process; the breaker catches a replica that passes `/health` but fails real requests.
- R4: the least-loaded healthy replica by the router's own in-flight count.
- O2 names `breaker_state` and the `kind` values `prefix`, `least-load` and `round-robin`. O3 names a breaker-state panel.
- What a failing replica looks like, from the engine's code:
  - 0045 item 15: an engine thread stuck mid-reply keeps `/health` at 200. The router's 30 s gap cuts its replies. This is the breaker's main case.
  - C1 (decision 0003): 503 `queue_full` means busy; 503 `engine_unavailable` means not running or "the engine failed this request" (`server/app.py` `_unavailable`, `_failed`). A plain 500 is a server bug (decision 0011).
  - C1: "`[DONE]` is sent only after a complete reply." A streamed request the engine fails ends with `data: {"error": ...}`, then EOF and no `[DONE]`. The router reads that as a clean EOF today.

## Decision

1. **`Pick` hands out a lease.** The breaker's half-open state lets one trial through, so the claim of the trial must be made in the same call that chooses the replica, and its result must come back. The lease ties the in-flight count and the breaker report to one call:

   ```go
   type Outcome int
   const (
       NoVerdict Outcome = iota // the client left, or the replica was busy: says nothing of its health
       Succeeded
       Failed
   )

   type Breaker struct {
       Failures int           // consecutive failures that open it
       Cooldown time.Duration // open, before one trial is let through
   }
   var DefaultBreaker = Breaker{Failures: 5, Cooldown: 10 * time.Second}

   type State int // the gauge's value
   const ( Closed State = iota; HalfOpen; Open )

   func NewPool(addrs []string, b Breaker) *Pool
   func (p *Pool) Pick(tried []*Replica) (Lease, bool)
   func (r *Replica) Breaker() State

   type Lease struct { Replica *Replica /* unexported: trial flag */ }
   func (l Lease) Done(o Outcome) // exactly once per lease
   ```

   `Replica.Begin` goes: only a lease changes the in-flight count. The proxy writes `lease, ok := h.pool.Pick(tried)` and, in `attempt`, defers a call of `lease.Done` with the outcome the attempt sets.
2. **Breaker state** lives in `routing`, one per `Replica`, behind a `sync.Mutex`: `Pick`'s claim and `Done`'s report each read and write the state, the failure count, the open time and the trial flag together. The health loop stays the only writer of the health flag. The two are independent: `Pick` takes a replica only when it is healthy and its breaker admits.
   - Closed: admits. `Failed` adds one to the count, `Succeeded` sets it to 0. At `Failures` the breaker opens and keeps the time.
   - Open: refuses until `Cooldown` has passed. Then the `Pick` that reaches it moves it to half-open and takes the trial.
   - Half-open: refuses while the trial is out. The trial's `Succeeded` closes it, `Failed` opens it again with a new time, `NoVerdict` frees the trial for the next `Pick`.
   - Reports from leases that are not the trial are dropped while open or half-open. In closed, every report counts, even from a lease taken before an earlier opening.
   - The move from open to half-open happens at a `Pick`, so the gauge shows open until a request comes.
3. **Least load.** `Pick` takes, among replicas that are healthy and not tried, the one with the fewest in flight, and asks its breaker. When it refuses, `Pick` asks the next. Ties go round-robin: the scan starts one candidate later on each call, so idle replicas still take turns, evenly when one is down. The lease adds one to the count inside `Pick`. Two concurrent picks can both see the same minimum; the count is a load estimate, not a reservation, so no lock covers it.
4. **What the proxy reports.**
   Only `POST /v1/chat/completions` gives a verdict. The engine answers `GET /v1/models`, and refuses a bad request with a 4xx, without its engine thread, so those replies say nothing of the case the breaker is for (0045 item 15): a stuck engine thread behind a live HTTP server.
   - `Failed`: a failure before the reply's headers, the header timeout included; a status of 500 or more, except 503 `queue_full`; a reply cut mid-body or by the gap timer, a 503's body included; an SSE reply that ends without `data: [DONE]` (C1).
   - `Succeeded`: any other reply under 400 read to its end.
   - `NoVerdict`: the client left, at any point; 503 `queue_full`, since a full replica is working; a 4xx; every reply to `GET /v1/models`.
   The proxy reads `error.code` from the 503 body it already drains for a retry, under the gap timer, since that read can hold a half-open trial. A 503 whose body is not C1's error is `Failed`; one cut short is a connection failure, retried and never sent to the client. The retry rule of 0045 item 4 does not change otherwise.
5. **Metrics.** `ullm_router_breaker_state{replica}`, a gauge: 0 closed, 1 half-open, 2 open, read from the `Pool` at scrape time like the other gauges. `ullm_router_routing_decisions_total{kind}` counts `kind="least-load"` only; the `round-robin` series goes, since no rule picks by it (0029: no series for what does not exist). M5-T3 adds `prefix`.
6. **Router `GET /health`** adds `"breaker": "closed" | "half-open" | "open"` for each replica.
7. **Grafana:** a "Breaker state" panel, `max by (replica) (ullm_router_breaker_state)`, a state timeline with value mappings closed, half-open and open. `dashboard_test.go` already fails on a queried name the router does not export.
8. **Configuration:** `DefaultBreaker` in the binary, no CLI flag. Tests pass their own `Breaker`; unit tests replace the pool's clock.
9. **Tests:**
   - `routing`: every transition of R3 on a fake clock, one trial at a time, `NoVerdict` freeing the trial, stale reports dropped; least load, its round-robin ties, skipping a refusing breaker; `go test -race` with concurrent `Pick` and `Done` keeping in-flight at 0 at the end.
   - `proxy`: the outcome for each row of item 4, through `httptest` replicas.
   - `cmd/ullm-router`: a replica that answers `/health` with 200 and every request with 500 loses its traffic after 5 failures, gets one trial after the cool-down, and comes back when it serves again.
   - The chaos test passes a short `Cooldown`, so the restarted victim serves again within its current bound.

## Alternatives considered

- **The breaker in `proxy`**, a map from replica to breaker, with refused replicas passed to `Pick` as tried: `Pick` unchanged. Lost: who may take a request is decided in two packages, and a refused replica posing as tried confuses the retry count.
- **`Pick` unchanged plus `rep.Report(outcome)`**: no new type. Lost: two calls a caller must pair, `Begin` and `Report`, and a forgotten `Report` keeps a half-open trial out forever.
- **Count only transport failures, not status codes or a missing `[DONE]`**: no reading of the engine's bodies. Lost: a replica whose runner fails every request answers 503 `engine_unavailable` or streams an error event, passes `/health`, and never trips.
- **Count 503 `queue_full` as a failure**: simpler rule. Lost: a busy replica opens and sheds load onto the others, which then fill too.
- **The breaker state as one series per state** (`{replica, state}`, 0 or 1): the Prometheus StateSet form. Lost: three times the series for a panel that maps one number.
- **Keep `round-robin` as a policy behind a flag** for M5-T6's baseline: ready for the benchmark. Lost: an option nothing uses yet. M5-T6 adds it with its benchmark.

## Consequences

- One request a client can make the engine answer with a 500 every time can open the breaker for all clients after 5 tries. The router is local and has no keys until R9.
- A replica with an open breaker is out for at least 10 s, even when health checks pass.
- A half-open trial that streams a long reply keeps the replica out until it ends.
- A non-streamed reply sends its headers only when generation ends, so one that takes longer than 0045's 30 s header timeout is a failure, as well as a 502 to its client. Five such requests open a replica's breaker; about fifteen open all three for 10 s. Kept, because the header timeout is the only sign of a stuck engine thread that non-streamed traffic gives. The 30 s limit on non-streamed replies is 0045's.
- Least load counts the router's own in-flight requests only, not the engine's queue. A replica that another client uses directly looks idle.
