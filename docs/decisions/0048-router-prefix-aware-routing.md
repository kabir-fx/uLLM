# 0048: Router prefix-aware routing

**Status:** accepted · **Task:** M5-T3 (R5) · **Amends:** 0046 items 1 (`Pick` takes the request's prefix keys) and 5 (the `prefix` kind)

## Context

- 0046 built `routing.Pool.Pick(tried) (Lease, bool)`: the least-loaded healthy replica, not tried, whose breaker admits. The proxy calls it once per attempt and counts each pick as `kind="least-load"`.
- R5: fingerprint each request with a chained hash per message over its text. Keep an LRU-capped table from hash to replica. Route to the replica owning the longest matching prefix if it is healthy and not overloaded, otherwise fall back to R4. Record the request's hashes against the replica chosen. The tenant joins the chain from M8.
- E10 caches the prompt's full KV blocks in each engine. The router cannot see token IDs, so a per-message hash is the finest key it has. Turn N of a conversation repeats turn N−1's messages, so its keys start with turn N−1's.
- What changes the rendered prompt besides `messages` (`server/schemas.py` `ChatCompletionRequest`, `runner/mlx_runner.py` `render`): `tools` (rendered before the first message, unless `tool_choice` is `none`), `tool_choice`, `chat_template_kwargs`, and `cache_salt` (0039: requests with different salts never share blocks). Sampling fields, `stream` and `max_tokens` do not.
- The router is local and has no keys until R9.

## Decision

1. **Keys.** The proxy turns a `POST /v1/chat/completions` body into `[]uint64`, one key per message, in `internal/proxy` (`prefixKeys`). It reads the body once, before the first attempt.
   - `h0 = maphash(seed, json.Marshal({tools, tool_choice, chat_template_kwargs, cache_salt}))`, each field as its raw JSON, compacted by `Marshal`.
   - `h_i = maphash(seed, h_{i−1} as 8 bytes ‖ compacted JSON of message i)`. The key of message `i` names the whole prefix up to it.
   - The seed comes from `maphash.MakeSeed()` at process start. The table lives in memory, so keys need not survive a restart.
   - A body that is not a JSON object with a non-empty `messages` list gives no keys. The engine refuses it, and the router routes it by least load.
   - A body with more than `MaxPrefixKeys = 4096` messages gives no keys and goes by least load. The pool records keys under its lock: in review, one 8 MiB body of 2.8M empty messages held it for 220 ms and stalled every other pick. Each message costs several template tokens, so 4,096 messages of 10 tokens already fill Qwen3's 40,960-token context.
   - Whitespace does not change a key. Key order inside a message does: the same client serializes the same way each turn, and a miss costs only a cache miss.
2. **`Pick` takes the keys.** `routing` sees opaque keys and knows nothing of OpenAI:

   ```go
   func (p *Pool) Pick(tried []*Replica, prefix []uint64) (Lease, bool)

   type Lease struct {
       Replica  *Replica
       ByPrefix bool // the prefix rule chose Replica
       /* unexported as in 0046 */
   }

   const PrefixSlack = 4 // an owner with this many more in flight than the least loaded is overloaded
   ```

   `nil` keys give 0046's least load exactly. The proxy passes the same keys to every attempt of one request.
3. **The rule**, in one `Pick`:
   - Find the longest prefix in the table: scan the keys from the last to the first, and stop at the first one present. Its replica is the owner.
   - Take the owner when it is a candidate (healthy and not tried), its in-flight count is below the least candidate's count plus `PrefixSlack`, and its breaker admits. The lease has `ByPrefix` set.
   - Otherwise take 0046's least load among the candidates. Only the longest match is tried: a shorter match on another replica holds less of the prompt, and least load already spreads the rest.
   - Then record every key of the request against the chosen replica, at the front of the LRU. A key already in the table moves to the new replica.
4. **The table.** `routing.Pool` owns it: a `map[uint64]*list.Element` and a `container/list`, capped at `PrefixEntries = 1 << 16` keys, the least recently recorded evicted first. The lookup does not reorder the list: a pick that leases records every key of its request, the match among them. One `sync.Mutex` on the pool covers the lookup and, separately, the record. Two concurrent picks can both miss and record to different replicas. The last record wins, and both replicas hold the prefix.
5. **Recorded at pick, not at success.** R5 says "the replica chosen". A retry picks again and records again, so the replica that served owns the keys. A request that fails leaves its keys on a replica that may not hold the prefix. The next request then misses once, or the breaker sends it elsewhere.
6. **Metrics.** `ullm_router_routing_decisions_total{kind}` gains `kind="prefix"`, counted for a lease with `ByPrefix`. Every other pick stays `least-load`. A retry counts its own decision, as in 0046. No new series and no Grafana panel: the decision feed is M5-T4 (T6), and the hit rate is M5-T6's benchmark.
7. **Configuration:** `PrefixSlack` and `PrefixEntries` are constants, no CLI flag. Unit tests set the pool's unexported capacity.
8. **Tests:**
   - `routing`: the longest match wins over a shorter one on another replica; an owner that is down, tried, refused by its breaker, or overloaded falls back to least load with `ByPrefix` false; the overload bound is exact (in flight equal to least plus `PrefixSlack` is overloaded, one less is not); every key is recorded against the chosen replica, the fallback included; the LRU evicts the least recently recorded key at its capacity, a key recorded again is refreshed, and a request longer than the table keeps its longest keys; `go test -race` with concurrent `Pick` and `Done` on shared keys.
   - `proxy`: turn N+1's keys extend turn N's; whitespace does not change a key; a change in `tools`, `tool_choice`, `chat_template_kwargs` or `cache_salt` changes every key; a body that is not JSON, has no `messages`, or is a `GET /v1/models` gives none.
   - `proxy`, through `httptest` replicas: a second turn goes to the first turn's replica while the other replica is idle, and `routing_decisions_total{kind="prefix"}` counts it; a second turn whose owner has failed is retried on another replica and recorded there.

## Alternatives considered

- **A `prefix` table in the proxy that passes a preferred replica to `Pick`**: `routing` unchanged in its knowledge. Lost: the replica is decided in two packages, and the caller must pair a lookup, a pick and a record. 0046 rejected the breaker in the proxy for the same reason.
- **A `Policy` interface in `Pool`, with round-robin, least load and prefix as adapters**: ready for M5-T6's baseline. Lost: one adapter is used. M5-T6 adds the round-robin baseline with its benchmark (0046).
- **Record only on `Succeeded`**: a failed request claims nothing. Lost: concurrent requests that share a system prompt all miss until the first one ends, and R5 records at the choice.
- **Try shorter matches on other replicas when the owner is refused**: a few more hits. Lost: more rule for a prompt held in part, against the spec's single fallback.
- **Hash each message's raw bytes, not compacted**: no re-encoding. Lost: a client that re-indents its JSON misses every turn.
- **A relative overload bound** (owner over 1.5 × the least): scales with load. Lost: at low load, 2 against 1 already counts as overloaded. M5-T6 measures the bound against round-robin.

## Consequences

- A popular system prompt goes to one replica until that replica has `PrefixSlack` more requests than the idlest. Then the next request goes by least load and moves the key there, so the prompt's owner moves between replicas under load.
- A request with very many messages records one key per message and can evict most of the table. That costs cache hits, not correct replies. The router is local until R9.
- A client that changes the key order of its messages between turns never matches. It gets least load.
- The router does not see the engine's cache. An engine that evicted the prefix still gets the request. The engine then misses once and caches it again.
- `PrefixSlack = 4` is a starting value. M5-T6 measures prefix-aware routing against round-robin.
- The overload bound compares the owner with the least-loaded healthy, untried replica, whose breaker may refuse. Asking that breaker would claim its trial. So while a replica is healthy but its breaker is open, often with nothing in flight, the owner counts as overloaded from `PrefixSlack` open requests.
- Go's `encoding/json` matches field names without regard to case, and the engine's schema does not. A body with both `tools` and `Tools` can key as if it had different tools. That costs a cache hit, never a wrong reply.
- `X-Ullm-Replica` tells a client which replica owns a prefix it guessed, so it can learn whether another client sent those exact messages recently. `cache_salt` keeps salted requests apart, and the tenant joins the key in M8.
- Identical requests stick to one replica until it is overloaded. `make chaos` relied on least load spreading identical requests, so it now gives each request its own prompt.
