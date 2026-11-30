# M5-T3: Router prefix-aware routing

**State:** approved, with both open questions settled as recommended: an absolute `PrefixSlack` of 4, and decision 0048. Building.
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
