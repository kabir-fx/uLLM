# M3-T5: Prefix caching, equivalence with the cache on and off, `cached_tokens`

**State:** approved, building. You chose the recommended answer to all three open questions.
**Decision record:** [0036](../decisions/0036-prefix-caching.md) (the full design, for agents) · **Spec:** roadmap E10, task M3-T5

## The goal

A request whose prompt starts like an earlier prompt will reuse that prompt's KV blocks. It will prefill only the rest, and its reply will report the reused tokens as `cached_tokens`.

## The problem

- `BlockManager` can share a block that has a key, but nothing computes keys. Every block becomes Free when its request ends.
- `SeqLedger` refuses a first prefill that does not start at 0. So a runner cannot accept a prefix hit.
- `ContiguousKV` (E7) ignores block ids. It cannot serve a hit, but it stays the reference for rule 1.
- `cached_tokens` exists in the telemetry events and in the API schema, but it is always 0.
- Rule 1: greedy output equals mlx-lm. Rule 2: only the engine thread touches the blocks. Rule 3: `ullm.core` never imports MLX.

## How it works

```
 admission                         prefill step                      end of request
 Scheduler.schedule                runner.execute(PrefillPlan)       Scheduler.remove
   allocate_prompt(seq, prompt)      start = cached tokens             free(seq)
     keys of each full block         BlockKV gathers shared blocks     keyed blocks -> Cached
     shared = leading hits           and prefills the rest             other blocks -> Free
   admit(t, cached)                Scheduler.prefilled(req)
                                     cache_prompt(seq): new keys
```

1. `prefix_keys`, in `src/ullm/core/block_manager.py`, gives one key for each full block of 16 tokens. Each key hashes the key before it and the block's tokens with `blake2b`. So the same tokens after a different history get a different key.
2. `BlockManager.allocate_prompt` looks up the keys in order and stops at the first miss. The hits become the first blocks of the new table. It returns the number of cached tokens.
3. The hits never include the last prompt token. The runner must compute that token to get the next-token logits.
4. `BlockManager.cache_prompt` gives keys to the new full prompt blocks. The engine calls it only after the prefill step succeeds. So a key never points to a block without contents.
5. `SeqLedger`, in `src/ullm/runner/ledger.py`, accepts a first prefill that starts at a multiple of 16. It does this only when the runner reports `prefix_caching`.
6. `EngineConfig.prefix_cache` turns the cache on or off. `ullm serve --prefix-cache on|off` sets it. On is the default.
7. The reply's `usage.prompt_tokens_details.cached_tokens` shows the hits. A new counter, `ullm_kv_evictions_total`, counts the Cached blocks that the pool reused.

The agent measured the equivalence question before this design. A throwaway script ran the 10 golden prompts on the real model for 128 tokens. With a hit, 3 prompts differ from plain mlx-lm, at near-ties of 0.0, 0.125 and 0.25 logprob. The cause is the one in decision 0008: a forward of a different shape. With the same prefix in mlx-lm's own prompt cache, all 10 prompts give the same tokens as uLLM.

## What you get at the end

- `ullm serve --fake`, then the same request twice: the second reply shows `cached_tokens` above 0.
- `ullm serve --prefix-cache off` gives `cached_tokens` 0 on every reply.
- `make equivalence` runs every golden prompt twice with the cache on. At batch 1, the second run must give exactly mlx-lm's tokens with the same prompt cache. At batch 2, 4 and 8, each token must meet decision 0021's near-tie rule.
- `make equivalence` also runs the cache off, against plain mlx-lm, as before.
- Unit tests show that one changed early token gives zero hits.
- The block manager property test adds prompts that share prefixes. It checks that every shared block holds the prompt's own key at its index.
- The scheduler property test checks that `FakeRunner` gives the same tokens with the cache on and off.
- A server test shows `cached_tokens` in the reply, streamed and not.

What you do not get yet:

- TTFT with the cache on and off on workload B comes in M3-T9. Workload D comes in M6.
- The cache salt comes in M3-T7.
- Admission that counts hits as free room comes with preemption in M3-T6.
- Keys for blocks that a decode fills come in M3-T6, if its re-prefill needs them.

## Where this puts the project

```
M3  █ █ █ █ ▓ ░ ░ ░ ░
```

This slice opens M3-T6 and M3-T7. It also opens M5-T3, prefix-aware routing.

## What you approve

- **The block manager hashes.** It beat a design where the scheduler calls `lookup`, `allocate` and `register` itself. The one-block-fewer rule then stays in one module, with one property test. This goes against an alternative that decision 0032 rejected, and 0036 says why.
- **Keys after the prefill.** It beat keys at admission. A prefill that fails must not leave a keyed block without contents.
- **A whole last block is computed again.** For a prompt of a multiple of 16 tokens, the prefill runs 16 tokens, not only the last token. It beat copy-on-write of a shared block.
- **A runner capability.** `RunnerInfo.prefix_caching` is false for `ContiguousKV`. The engine refuses the cache on with such a runner at startup.

Open questions, with my recommended answers:

1. What is the reference for rule 1 with a hit? I recommend mlx-lm with the same prefix in its prompt cache, and an exact match. The other option is plain mlx-lm with decision 0021's near-tie rule, which loosens rule 1 at batch 1.
2. Do blocks that a decode fills get keys now? I recommend no. Only prompt blocks get keys in M3-T5, and M3-T6 adds decode blocks if it needs them.
3. Is the cache on by default? I recommend yes, with `--prefix-cache off` for the comparison runs.

## What can go wrong

- One changed early token, such as a timestamp in a system prompt, gives zero hits. You see the hit counter stay flat while similar traffic repeats.
- Tenants share blocks until M3-T7. One tenant can measure TTFT to learn if another tenant sent a prefix.
- A hit gives tokens that can differ from plain mlx-lm at a near-tie. The cached reference test shows that this is mlx-lm's own arithmetic, not a bug.
- A prompt of 16 or 32 tokens with every block cached still prefills 16 tokens.

## Words

| Word | Meaning |
|---|---|
| key | The chained hash of one full block and every block before it. |
| hit | A full prompt block whose key the pool already holds. |
| Cached block | A block that no request uses, which keeps its key and contents for a later hit. |
| eviction | The pool takes the oldest Cached block for a new request and drops its key. |

## Learn from this slice

A chained hash makes a key stand for the whole prefix, not one block. The KV of a token depends on every token before it. So two equal blocks after different histories must get different keys.

A prefix cache changes the shape of the prefill forward. A different shape can flip a greedy near-tie in bf16. So the honest reference is mlx-lm on the same work: the same prefix in its prompt cache.

Test yourself: a prompt has 32 tokens, and both of its blocks are cached. How many tokens does the prefill run, and why?

<details><summary>Answer</summary>

It runs 16 tokens. The hits stop before the last prompt token, so only the first block is shared. The runner computes the second block again to get the next-token logits.

</details>

## Result
