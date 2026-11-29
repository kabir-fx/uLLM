# M3-T7: Cache salt, and the timing side channel

**State:** DONE at `7d4a70b`. Read the Result, then run `/ship`.
**Decision record:** [0039](../decisions/0039-cache-salt.md) (the full design, for agents) · **Spec:** roadmap E12, E10, task M3-T7

## The goal

A client can send `cache_salt` with a chat request. Requests with different salts never share KV blocks, so one tenant cannot learn what another tenant sent.

## The problem

- The prefix cache shares blocks between all requests. A reused block makes the first token come sooner.
- So a client can guess another client's prompt and measure TTFT. A fast reply tells it that somebody sent that prefix.
- The `cached_tokens` field in each reply tells the same thing, with no noise (decision 0037).
- Since decision 0038, a preempted request gives keys to the blocks of its reply too. The salt must cover those keys.
- Today the server ignores a `cache_salt` field and logs its name.

## How it works

```
 client                    server                    engine thread
 POST {cache_salt: "a"} -> ChatCompletionRequest  -> Submit.cache_salt
                           checks: non-empty str     Scheduler -> BlockManager
                                                       table remembers salt "a"
                                                       keys = chain from root("a")
```

1. `prefix_keys`, in `src/ullm/core/block_manager.py`, starts the key chain from a root. No salt gives the old root of zero bytes. A salt gives a blake2b digest of the salt.
2. `BlockManager.allocate_prompt` stores the salt on the sequence's table. `cache_held` uses that stored salt. So the keys of one sequence always come from one salt.
3. `Submit` and `Request`, in `src/ullm/core/`, carry the salt. The `Scheduler` gives it to the block manager.
4. `ChatCompletionRequest`, in `src/ullm/server/schemas.py`, accepts `cache_salt` of 1 to 256 characters. Another value gets a 400 reply.
5. The salt goes in no event, log, metric or reply.
6. `scripts/side_channel.py` runs the attack against a real server. It writes its results to `bench/results/m3/side-channel/`.

The script has three conditions: no salt, different salts, and the same salt. For each prefix length, it runs 40 trials. In each trial, the victim sends a random secret prefix. Then the attacker sends that secret or a different random prefix, at random. The attacker guesses from TTFT and, separately, from `cached_tokens`.

## What you get at the end

- `uv run python -m scripts.side_channel --port 8000 --out <dir>` against `ullm serve`.
- `bench/results/m3/side-channel/summary.md`: the accuracy of each guess, per condition and length, with a 95% interval.
- Unit tests show that different salts give different keys, and that no salt gives the old keys.
- A block manager test shows that a request with another salt gets no hit.
- An engine test preempts a salted request, then shows that its reply blocks hit only with the same salt.
- API tests show that the server accepts the salt and refuses an empty one.
- New rows in `docs/CLAIMS.md` for the before and after results.

What you do not get yet:

- A salt derived from the API key comes in M8.
- Benchmarks of the cache with workload B come in M3-T9.

## Where this puts the project

```
M3  █ █ █ █ █ █ ▓ ░ ░
```

This slice opens the per-tenant salt of M8.

## What you approve

- **The salt seeds the root of the key chain.** This beat a table indexed by salt and key, and one pool for each salt. E10 and decision 0037 name the root, and it adds no state.
- **The table keeps the salt.** This beat a salt argument on `cache_held`. A caller then cannot mix two salts in one sequence.
- **A limit of 256 characters on the salt.** The review found that the engine hashes the salt again on each step while its request waits. Without a limit, a salt of megabytes costs the engine thread milliseconds on each step.

Open questions, with my recommended answers:

1. What does a request without a salt get? I recommend one shared namespace, as now and as in vLLM. The benchmark groups then do not change. The other option makes each request without a salt private, which stops all sharing.
2. How do we prove the salt covers reply blocks? I recommend an engine test on `FakeRunner` with a forced preemption. The other option forces a preemption on the real server from the script. That needs the smallest pool and depends on timing.
3. Which prefix lengths and how many trials? I recommend 32, 256 and 1,024 tokens, with 40 trials each, and seed 0. A short prefix shows where the TTFT channel gets weak.
4. Does the script also run the same-salt condition? I recommend yes. It shows that sharing inside one tenant still works, which is the cost the salt adds across tenants.

## What can go wrong

- Clients that used one common system prompt get fewer hits when they use different salts. You see lower `cached_tokens` and a slower TTFT. This is the cost, not a fault.
- Before M8, the client chooses its salt. A client that knows another tenant's salt shares its blocks.
- The script runs one request at a time on an idle server. Under load, the TTFT guess gets worse. The `cached_tokens` guess does not.

## Words

| Word | Meaning |
|---|---|
| cache salt | A string that a client sends, which puts its blocks in a separate namespace. |
| namespace | The set of keys that one salt makes. Requests share blocks only inside one namespace. |
| root | The first value of the key chain. The salt sets it. |
| side channel | Information that leaks through time or a counter, not through the reply text. |

## Learn from this slice

A cache that tenants share leaks information. A hit makes the work faster, and the client can measure the speed.

A chained hash makes the salt cheap. Each key covers every block before it. So a different root changes every key that follows it.

**Test yourself:** why does the salt also protect the blocks that a preempted reply leaves in the cache?

<details><summary>Answer</summary>

`cache_held` makes their keys from the salt that the sequence's table stored. So the reply blocks are in the same namespace as the prompt blocks.

</details>

## Result

**DONE.** The proof is VERIFIED at `e67a3d4`, by the verifier. The review is READY at `e67a3d4` from the first reviewer, and NOT READY from the second. A scoped re-check is READY at `7d4a70b`, after the fixes. `make ci` passed at `7d4a70b`.

Changes against the plan:

- The salt now has a limit of 256 characters. You approved no limit. The second reviewer found that the engine hashes the salt again on each step while its request waits. A salt of megabytes cost the engine thread milliseconds on each step. The fix came with a failing test first.
- `Submit` refuses a salt that does not encode to UTF-8. Only an in-process caller can send one, because JSON cannot carry it.
- A new engine test shows that the scheduler counts hits on running blocks only under the head's own salt.
- Decision 0039 now says that exactly half of the trials are positive. So 20 of 40 is what an attacker gets that always guesses "not sent".

The run in `bench/results/m3/side-channel/` gave these results:

- With no salt, the attacker was right in 40 of 40 trials at 32, 256 and 1,024 tokens. TTFT and `cached_tokens` gave the same result.
- With different salts, each probe reported 0 cached tokens. Both guesses were right in 20 of 40 trials.
- With the same salt, the attacker was right in 40 of 40 trials. So one tenant keeps its own hits.
- The verifier ran the script again and got the same shape.

What is not proven:

- The TTFT channel under load. The script sends one request at a time.
- A salt near the real body cap of about 6 MB through `ullm serve`. The re-check sent 70,000 characters through the test app, and the server refused it.

What passes to later slices: M8 makes the salt from the API key. M3-T9 measures the cache on workload B.

Read these yourself:

- `src/ullm/core/block_manager.py:183`: `cache_held` must use the salt of the table, not a salt from the caller.
- `src/ullm/core/engine.py:35`: the limit and the UTF-8 check on `Submit`.
- `scripts/side_channel.py:226`: the trial loop, where the attacker uses its own salt and the victim uses the other salt.
