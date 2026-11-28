# 0036: Prefix caching: the block manager hashes prompts, and blocks join the cache after their prefill

**Status:** accepted · **Task:** M3-T5 (E10)

## Context

- Decision 0032 built `BlockManager` with opaque keys: `allocate(..., shared=...)`, `register`, `lookup`. It left hashing to M3-T5, and its point "Consequences" says a hit must pass one block fewer as `shared`, so the last prompt block is the sequence's own.
- Decision 0034's `BlockKV` already runs a prefill at `start > 0` on a cache gathered from the table's first blocks, and cuts only blocks `start // block_size` onward. A `release` drops only the `freed` blocks, so a Cached block keeps its contents. `ContiguousKV` (E7) ignores block ids and cannot serve a hit.
- `SeqLedger` refuses a prefill whose `start` differs from the tokens the runner holds. After `add`, that is 0. C3 v2 has no way to say "the first `start` tokens are in shared blocks".
- `ReqAdmitted.cached_tokens` and `TokenUsage.cached_tokens` exist in C2 and are always 0. `ullm_prefix_cache_hit_tokens_total` counts them. `Usage.of(..., cached_tokens=)` exists. `Finished` does not carry the figure.
- Admission (decision 0035) sums each running request's reservation of `ceil((prompt + max_tokens) / block_size)` blocks. A shared block is counted once per sharer, so the sum still bounds the blocks in use.
- Measured on the real model (Qwen3-0.6B bf16, all 10 golden prompts, 128 tokens), first with a throwaway script before this design, then with the built test: a prefill that starts after a cached prefix gives plain mlx-lm's greedy tokens for 7 prompts. `palindrome`, `primes` and `summarise` differ, at mlx-lm top-2 margins of 0.0, 0.125 and 0.25. The cause is decision 0008's: a forward of another shape flips a near-tie. Against mlx-lm's own `generate_step` given a prompt cache that holds the same prefix (made by `model(prompt[:-1])` and `trim_prompt_cache`), all 10 are equal. To see the three differences, set `cached=0` in the `reference` call of `test_a_prefix_hit_gives_mlx_lms_tokens_from_the_same_prompt_cache` and run it with `ULLM_GOLDEN_TOKENS=128`.

## Usage

```python
# Scheduler.schedule, admitting the head
cached = self._blocks.allocate_prompt(req.seq, req.prompt, share=self._prefix_cache)
req.admit(t, cached)  # ReqAdmitted(cached_tokens=cached)
plan = req.prefill_plan(self._blocks.table(req.seq))
# prompt of 40 tokens, its first block cached: cached == 16
# PrefillPlan(seq=7, token_ids=prompt[16:], start=16, blocks=(3, 11, 12))   # 3 is shared

# Engine._step, after runner.execute(plan) returned
if scheduled.admitted is not None:
    self._scheduler.prefilled(scheduled.admitted)  # its own full prompt blocks get keys

# the reply
Finished(text, reason, prompt_tokens=40, completion_tokens=12, cached_tokens=16)
# {"usage": {"prompt_tokens": 40, ..., "prompt_tokens_details": {"cached_tokens": 16}}}

# startup
EngineConfig(prefix_cache=True)  # the default; ullm serve --prefix-cache on|off
MLXRunner(model, info, kv="contiguous").info().prefix_caching  # False
Engine(contiguous_runner, ..., EngineConfig(prefix_cache=True))  # ValueError
```

## Shape

1. **Keys.** `prefix_keys(tokens, block_size) -> list[BlockKey]` in `ullm.core.block_manager`, one key per full block: `h_i = blake2b(h_{i-1} || tokens_i, digest_size=16)`, the tokens packed as little-endian `uint32`, `h_{-1}` sixteen zero bytes, the key the digest as an int. M3-T7 seeds `h_{-1}` from the cache salt. A cryptographic hash, because a collision makes one request read another's KV, and prompts come from clients.
2. **`BlockManager.allocate_prompt(seq, prompt, share) -> int`.** It computes the prompt's keys and keeps them on the table. With `share`, it looks up the keys of the first `(len(prompt) - 1) // block_size` blocks and stops at the first miss. The hits are the `shared` blocks of `allocate`. It returns the cached tokens, `len(hits) * block_size`. The cap keeps at least the last prompt token for the prefill, and makes the last prompt block the sequence's own (0032). Without `share`, it is `allocate(seq, len(prompt))` and returns 0.
3. **`BlockManager.cache_prompt(seq)`.** It registers the keys of the table's full prompt blocks after the shared ones. A key that another block holds stays unregistered (0032 point 4). The engine calls it through `Scheduler.prefilled(req)` only after the prefill step returned, so a block takes a key only once its K and V are in the store. A prefill that raises leaves its blocks without keys, and `free` makes them Free.
4. **Only prompt blocks.** A block that a decode fills gets no key in M3-T5. M3-T6 adds them if its re-prefill needs them.
5. **C3 v3.** `RunnerInfo.prefix_caching: bool = True`. Invariant 2 gains one case: a sequence's first prefill may start at a multiple of `block_size` when `prefix_caching` is true. Its first `start` tokens are then in its table's first `start // block_size` blocks, which another sequence filled. `SeqLedger` checks both conditions before any forward. `MLXRunner(kv="contiguous")` reports `prefix_caching=False`. `FakeRunner` holds no KV, so it reports what its `info` says, true by default.
6. **The choice.** `EngineConfig.prefix_cache: bool = True`, `ullm serve --prefix-cache on|off`. `Engine` raises `ValueError` when it is on and the runner reports `prefix_caching=False`. With it off, nothing gets a key, so no block is ever Cached: the engine behaves as in M3-T4.
7. **Reporting.** `Request.admit(t, cached)` sets `prefilled = cached` and emits it on `ReqAdmitted`. `ReqFinished.usage.cached_tokens` and `Finished.cached_tokens` carry it. The server passes it to `Usage.of`, streamed and not.
8. **Metrics.** The hit rate is `ullm_prefix_cache_hit_tokens_total / (that + ullm_prompt_tokens_total)` in PromQL: the prompt counter counts prefilled tokens, which no longer include hits. `KvUsage.evictions` carries `BlockManager.evictions`. `ullm_kv_evictions_total` is a counter that `Metrics.render` advances by the difference since the last scrape.

`cache_prompt` keys every full prompt block, so it is correct only while one step prefills the whole prompt. E13's chunked prefill must call it after the last chunk, or key only the blocks written so far.

What this does not do: change admission (a hit does not let a request in sooner, until M3-T6's rule), copy a block on write, share a partial block, salt the chain (M3-T7), or measure TTFT (M3-T9 runs workload B with the cache on and off).

## Failure and operation

- **Twice.** `allocate_prompt` of a live `seq` raises, as `allocate` does. `cache_prompt` a second time finds every block already keyed by itself and does nothing.
- **A raise halfway.** `allocate_prompt` changes nothing when it raises `OutOfBlocks` (0032 point 7). A raising prefill never reaches `cache_prompt`.
- **Concurrent writers.** None: the engine thread owns the manager and the store (rule 2). A shared block is full and read-only, and `BlockKV._cut` starts at `start // block_size`, so a prefill never writes a shared block.
- **Trust boundary.** Prompt token ids come from clients through the tokenizer. The key is a 128-bit cryptographic digest, so a client cannot build a collision. Different tenants share blocks until M3-T7's salt, which is E12's timing side channel. `cached_tokens` in each reply is a sharper channel than TTFT: it tells a client, to 16 tokens and with no noise, whether another request already sent the same prefix. The salt closes both, and E12's demonstration should read both.
- **In production.** `cached_tokens` in each reply and on `ReqAdmitted`, the hit-token counter, `ullm_kv_blocks{state="cached"}` and `ullm_kv_evictions_total`. One changed early token, such as a timestamp in a system prompt, gives zero hits: the hit counter stays flat while traffic repeats.

## Trade-offs accepted

- We accept that a prompt whose length is a multiple of 16 prefills its whole last block, up to 15 tokens more than E10's "recompute the last prompt token", in exchange for no copy-on-write of a shared block.
- We accept that rule 1 with a hit is held against mlx-lm with the same prompt cache, not against plain mlx-lm. Three of ten golden prompts differ from plain mlx-lm at near-ties. The cached reference is mlx-lm's own arithmetic on the same work.
- We accept that a shared block counts once per sharer in the admission sum (0035), so hits do not raise concurrency until M3-T6.
- We accept that the manager now knows token ids, against 0032's alternative "hashing inside the manager now". The prompt-to-blocks rule then lives in one module with one property test.

## Alternatives considered

- **The scheduler drives it: a `prefix` module hashes, and the `Scheduler` calls `lookup`, `allocate(shared=...)` and `register`.** The manager's interface stays as 0032 left it. It lost because the scheduler coordinates three calls for one operation, and the one-block-fewer cap and the keys between admission and the end of the prefill live outside the manager's property test.
- **Register at admission.** No engine call after the step. It lost because a prefill that raises leaves keyed blocks without contents, which become Cached and later hits read garbage.
- **Share every full block and recompute only the last token.** It needs a write of position `L - 1` into a shared block, so copy-on-write. More code for at most 15 tokens.
- **The ledger infers a hit from `start > 0` without a capability.** `ContiguousKV` would then see a hit and fail after validation, a state that `prefix_caching` makes impossible at startup.
- **Rule 1 with a hit against plain mlx-lm, with 0021's near-tie allowance.** It loosens rule 1 at batch 1, where an exact reference exists.
