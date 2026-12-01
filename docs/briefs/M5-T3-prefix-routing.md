# M5-T3: Router prefix-aware routing

**State:** DONE at `99bebeb`. VERIFIED at `f394fa2` and READY at `f394fa2`, both covering the fixes through `99bebeb`, with 3 agent runs. Next: `/ship`.
**Decision record:** [0048](../decisions/0048-router-prefix-aware-routing.md) (the full design, for agents) · **Spec:** roadmap M5-T3 (R5)

## The goal

The router sends each turn of a conversation to the replica that served the turn before. That replica holds the prompt in its prefix cache, so the next turn starts faster.

## The problem

- `Pick` takes the least-loaded replica. Turn 2 of a conversation goes to any replica, and that replica must compute the whole prompt again.
- The router does not see token IDs. It sees only the JSON body, so its key must come from the messages.
- `tools`, `tool_choice`, `chat_template_kwargs` and `cache_salt` change the prompt that the engine builds. Two requests that differ in these must not share a key.
- One popular system prompt must not put all the requests on one replica. R5 asks for an overload check.
- Health and the breaker still decide first (decision 0046). Prefix routing only chooses among the replicas that can take the request.

## How it works

```
proxy ── prefixKeys(body) ── [h0..hn] ──▶ Pool.Pick(tried, keys)
                                            │
                    longest key in table? ──┤
                       │ yes: owner usable  │ no, or owner down, tried,
                       ▼                    ▼ refused, or overloaded
                  Lease{ByPrefix}      least load (0046)
                       └────── record every key ──▶ chosen replica (LRU table)
```

1. `internal/proxy` (`prefixKeys`): it makes one key per message. Each key is a hash of the key before it and the message. So the key of message 5 names messages 1 to 5. The first key also covers the tools, the template options and the cache salt.
2. `internal/routing` (`Pool.Pick`): it finds the longest prefix of the request in its table. It takes that replica if the replica is healthy, not tried, admitted by its breaker, and not overloaded.
3. `internal/routing`: "overloaded" means at least `PrefixSlack` (4) more open requests than the least-loaded replica.
4. `internal/routing`: after each choice, the pool records every key of the request against the chosen replica. The table keeps 65,536 keys and drops the least recently recorded first.
5. `internal/metrics`: `routing_decisions_total{kind="prefix"}` counts the picks that the prefix rule made.

The agent read the request schema in `server/schemas.py` and `render` in `runner/mlx_runner.py`. They show which fields change the prompt. The agent also read the Go 1.25.5 source. `json.Marshal` compacts raw JSON, so a change in whitespace does not change a key.

## What you get at the end

- Send two turns of one conversation to the router. The `X-Ullm-Replica` header names the same replica both times.
- `curl 127.0.0.1:8000/metrics` shows `kind="prefix"` next to `kind="least-load"`.
- Unit tests for the longest match, each reason to fall back, the exact overload bound, and the LRU.
- Key tests: turn 2's keys start with turn 1's keys. Whitespace does not change a key. A different tool list changes every key.
- A proxy test: turn 2 goes to the replica of turn 1 while another replica is idle. When that replica fails, the retry goes elsewhere and the keys move there.

What you do not get yet:

- A measured hit rate and TTFT against round-robin: M5-T6.
- Routing decisions in the terminal: M5-T4.
- The tenant in the key: M8.

## Where this puts the project

```
M5  ██▓░░░
```

This slice opens M5-T6, the routing benchmark, after M5-T4 and M5-T5.

## What you approve

1. `Pick` takes the keys, and the table lives in `internal/routing`. The other option was a table in the proxy that tells `Pick` which replica it prefers. Then two packages decide where a request goes.
2. The proxy makes the keys, and `routing` sees only numbers. So `routing` knows nothing of the OpenAI body.
3. The pool records the keys when it chooses a replica, not when the reply succeeds. R5 says this. With a record on success, requests that arrive together all miss until the first one ends.
4. Only the longest match is tried. If its replica cannot take the request, least load decides. A shorter match on another replica holds only part of the prompt.
5. The key covers `tools`, `tool_choice`, `chat_template_kwargs` and `cache_salt`, and no other field. Sampling fields do not change the prompt.
6. `PrefixSlack` and the table size are constants, with no CLI flag.

Open questions:

- **The overload bound.** Recommended: an owner is overloaded at 4 or more open requests above the least-loaded replica. The engine runs 16 rows at once, so 4 extra requests do not queue. The other option is a ratio, such as 1.5 times the least. At low load, a ratio counts 2 against 1 as overloaded. M5-T6 will measure the bound.
- **Decision number.** Lane A has 0047 on its branch. Recommended: this slice takes 0048.

## What can go wrong

- A popular system prompt moves between replicas under load. Each replica that takes it computes it once.
- A request with very many messages can push most keys out of the table. You will see fewer `prefix` decisions for a while. Replies stay correct.
- A client that changes the key order inside its messages between turns gets no match. It gets least load.
- The router does not see the engine's cache. If the engine dropped the prefix, the turn misses once there.
- A failed request leaves its keys on its replica. The next turn can miss once, or the breaker sends it elsewhere.

## Words

| Word | Meaning |
|---|---|
| prefix key | A hash that names one request's messages from the first up to one message. |
| owner | The replica that the table names for a prefix key. |
| `PrefixSlack` | The number of extra open requests that makes an owner overloaded. |
| `ByPrefix` | The lease field that says the prefix rule chose the replica. |

## Learn from this slice

The router cannot see the engine's cache, so it keeps its own guess. The guess is cheap to be wrong about. A wrong guess costs one prefill, never a wrong reply.

A chained key lets one lookup name a whole prefix. Turn 2 contains turn 1, so the key of turn 1's last message is also in turn 2's list.

Affinity and balance pull against each other. The overload check gives up a cache hit when one replica has much more work than the others.

**Test yourself:** two replicas, A and B. Turn 1 went to A. A is now in the breaker's open state. Where does turn 2 go, and who owns its keys after?

<details>
<summary>Answer</summary>

Turn 2 goes to B by least load, because A's breaker refuses it. The pool then records all of turn 2's keys against B. So turn 3 goes to B, which now holds the whole conversation.

</details>

## Result

DONE at `99bebeb`. `make ci` passed at `99bebeb`. The chaos test passed, and the eval gate scored 20 of 20.

- The verifier said VERIFIED at `f394fa2` for all 7 claims. It ran the built router in front of `ullm serve --fake` replicas:
  - Turn 2 went to turn 1's replica for 8 of 8 conversations, with 2 and with 3 replicas. `/metrics` showed `kind="prefix"` 8 and `kind="least-load"` 8.
  - A build whose proxy passes no keys sent turn 2 elsewhere 8 times out of 8.
  - 14 streams of one conversation spread 4, 4 and 6 once the owner was 4 requests above the least loaded.
  - When turn 1's replica was killed, turn 2 was answered elsewhere and turn 3 followed it.
- The review said NOT READY at `f394fa2`:
  - One 8 MiB body of empty messages gave 2.8M keys, and recording them held the pool's lock for 220 ms. That stalled every other pick. Now a request over `MaxPrefixKeys` (4,096) messages gets no keys and goes by least load. With the fix, the stall was 32 µs.
  - 0046 did not name its amendment by 0048. It does now.
  - Whitespace inside the prompt options had no test. It has one now, and that test fails when the options are hashed raw.
- READY covers the fix commits through `99bebeb` by `verdicts.md`: each fix's reproduction fails before it and passes after. I judged the key cap not to change the design. It adds one constant and one bound on input, but no interface or algorithm. A scoped re-check is yours to ask for.

Changes against the plan:

- `MaxPrefixKeys = 4096` is added (0048 item 1).
- The table's lookup does not refresh a key. Every leased pick records all its keys, the match among them. So a refresh in the lookup could not be seen (0048 item 4).
- `make chaos` gives each request its own prompt. With one shared prompt, the requests after the restart stayed on one replica. So the check that the restarted replica serves again failed. No assertion changed.
- 0048's Consequences gained three review notes:
  - The overload baseline can be a replica whose breaker is open.
  - Go matches JSON field names without regard to case.
  - `X-Ullm-Replica` shows which replica owns a guessed prefix.

Not proven:

- Behaviour with the real MLX engine. Only fake replicas were used. The cache-hit benefit is M5-T6's to measure.
- Eviction past 65,536 keys through the router. The unit test covers eviction at a smaller capacity.
- Requests that arrive at the same instant against the overload bound. The verifier's arrived 150 ms apart.

Passes to later slices: M5-T6 measures `PrefixSlack` and the hit rate against round-robin. M5-T4 shows the decisions in the terminal. M8 adds the tenant to the key.

Read these yourself:

- `router/internal/routing/pool.go:179`: the owner check. The baseline is `open[0]`, the least-loaded candidate whether or not its breaker admits.
- `router/internal/routing/pool.go:212`: `record`, which moves existing keys and evicts the back of the list, under `p.mu`.
- `router/internal/proxy/prefix.go:25`: `prefixKeys`, which fields go into the first key and what gives no keys.
