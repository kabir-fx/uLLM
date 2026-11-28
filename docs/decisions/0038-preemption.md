# 0038: Preemption: the newest row releases its sequence, and re-prefills its whole context when admitted again

**Status:** accepted · **Task:** M3-T6 (E11) · **Supersedes:** the block reservation of [0035](0035-block-admission.md)

## Context

- Decision 0035 admits a request only when every row's reservation, `ceil((prompt + max_tokens) / block_size)` blocks, fits the pool, because a decode that finds the pool empty had no legal move. E6 says M3-T6 replaces it with "the prompt after prefix hits, plus a small watermark".
- Decision 0020's padded slot bound (`rows x longest(prompt + max_tokens) <= max_kv_slots`) bounds the working tensor of layout B (decision 0033). It is a separate memory from the pool.
- `RequestState` already has `RUNNING -> PREEMPTED -> WAITING`. C2 has `req.preempted` (`completion_tokens`, `blocks_freed`). `check_trace` accepts `req.admitted` after `req.preempted`. `Metrics` counts it as `ullm_preemptions_total`. The terminal has a preempted tab. Nothing in the engine emits it yet.
- The sampler draws a sampled row with a key from `(seed, position)` (decision 0009), so it has no state between steps but the seed.
- `SeqLedger.release` deletes the id. `add` refuses only a live id, so a released id can be added again, and it starts empty. C3's text does not say so.
- `pool_blocks` refuses a pool under one `max_model_len` request. So one row alone never runs the pool out: every other block can be Free or Cached.
- Measured on the real model (Qwen3-0.6B bf16, the 10 golden prompts, 64 tokens, batch 1; `bench/results/m3/preemption-reference/`, first run before this design and rerun for the record): a sequence released after `k` sampled tokens (`k` in 1, 3, 8, 17, 33, 50), added again and prefilled with its prompt and those `k` tokens, continues with plain mlx-lm's tokens in 53 of 60 runs for both layouts with a full re-prefill, and in 54 of 60 when its full blocks are reused. `palindrome`, `translate` and `summarise` differ at mlx-lm top-2 margins of 0.0 and 0.125: decision 0008's cause, a forward of another shape. Against mlx-lm restarted from the same context (its `generate_step` given prompt plus the `k` tokens; with reused blocks, its own decode cache trimmed to the same block boundary first), 60 of 60 are equal in both modes.

## Usage

```python
# Scheduler.schedule, a decode step: every row writes one token
sched = scheduler.schedule(t)
sched.preempted  # ((req, freed_block_ids), ...): newest first, already WAITING at the front

# Engine._step, before runner.execute(sched.plan)
for req, freed in sched.preempted:
    runner.release(req.seq, freed)  # the runner forgets the sequence
# a later step admits it again: runner.add(req.seq, req.sampling), then
# PrefillPlan(seq, token_ids=req.context[cached:], start=cached, blocks=...)
# where req.context == prompt + every token sampled so far
```

## Decision

1. **Admission** (`Scheduler._fits`): the head joins when rows `<= max_num_seqs`, decision 0020's padded slot bound holds (unchanged), and the blocks its context needs after prefix hits, plus a watermark of one block per row after it joins, fit the Free and Cached blocks that the hits do not revive. A head that would run alone needs no watermark: no other row can take a block from it, and the pool holds a whole `max_model_len` request. Without that exception, a lone request whose context fills the pool's last block never joined, and the engine spun (found in review). The 0035 reservation is deleted.
2. **Making room** (E6 step 2, in `Scheduler.schedule` before a decode): while the rows whose last block is full outnumber the Free and Cached blocks, preempt the newest row (`_running[-1]`). It may be the row that needs the block. A preempted request goes to the front of the waiting queue, so several preempted in one step keep their admission order.
3. **Preempting** (`Request.preempt`, one method): `RUNNING -> PREEMPTED -> WAITING`, emits `ReqPreempted`. Its `blocks_freed` counts the blocks the table released, whatever each becomes: Free, Cached, or still in use by a sharer. With the prefix cache on, the scheduler first gives keys to every full block of the KV the row holds (prompt and decode blocks), so they become Cached on `free` and the re-prefill hits them. With it off, they become Free.
4. **The runner** (C3 v4, a text change only): a released `SeqId` may be added again and starts empty, so its first prefill may again start at a block boundary. The engine releases the victim before the step's `execute` and adds it again when it is admitted. No new runner method.
5. **The re-prefill**: `Request.context` is the prompt plus every sampled token. Its prefill samples once at its end, at position `len(context)`: the token the next decode would have given, with the same sampler key. The request's stop check and detokenizer are untouched, so the client sees a pause and no repeated text.
6. **Request accounting**: `prefilled` counts context tokens in the KV while PREFILLING. `kv_tokens` is 0 while WAITING. A resumed request emits `ReqAdmitted` again (its own `cached_tokens` and `queue_ms`), and no second `ReqFirstToken`. `usage.cached_tokens` keeps the first admission's hits: it describes the client's prompt.
7. **Rule 1 with a forced preemption**: at batch 1, through `MLXRunner`, exactly mlx-lm restarted from the context the sequence held, as measured above. Through the engine, preemption needs two rows, so decision 0021's near-tie rule holds at 2, 4 and 8, on a pool small enough that the trace shows preemptions. The test shrinks `max_model_len` in the runner's `RunnerInfo` so the pool may be small; no production hook.

## Consequences

- With the default pool (`max_kv_slots` tokens), decision 0020's bound still caps the sum of reservations, so preemption fires only when `--kv-pool-gib` sets a smaller pool, or by block rounding. A smaller pool is now safe instead of idle.
- A request without a seed draws a new seed when it is added again. `seed=None` promises no reproducibility, and every position's key is independent, so the reply is still a valid sample.
- A request can be preempted and admitted again repeatedly when the pool is too small for the batch. Each admission samples a token, so every request still progresses, but with the cache off each resume recomputes the whole context: prefill work grows with the square of the reply. `ullm_preemptions_total` shows it, as E11 says.
- **Trust boundary.** Generated tokens now become prefix keys: at preemption, and in the resumed prefill's `cache_prompt` over its context. So decision 0037's `cached_tokens` channel widens. A client that guesses another request's prompt and a continuation of its reply learns, 16 tokens at a time, whether that reply was generated, even for a sampled reply it could not reproduce. A client can also force preemptions by filling the pool. M3-T7's salt must cover these keys too; E12's demonstration should read both.
- A resumed request counts its sampled token in `ullm_generation_tokens_total` at its prefill step, as no second `ReqFirstToken` marks it (found in review). `ullm_prompt_tokens_total` counts the context tokens a re-prefill computes: work done.
- Each admission emits `ReqAdmitted`, so `ullm_queue_seconds` observes a resumed request's wait since its preemption, and `ullm_prefix_cache_hit_tokens_total` counts its re-prefill's hits: work saved, as the token counters count work done (decision 0024).
- The fake server cannot show a preemption: its pool is `--max-kv-slots` tokens, and decision 0020's bound keeps the KV under it. The real model shows one at the smallest pool (`bench/results/m3/preemption-serve/`): `ullm serve --kv-pool-gib 4.375 --max-kv-slots 163840 --max-num-seqs 16`, then 16 concurrent requests of 5,501 to 6,207 prompt tokens and `max_tokens` 300. With the cache on and off, all 16 finished with 300 tokens, and `ullm_preemptions_total` was 1.
- Decode blocks get keys only at preemption. A later request whose prompt contains a preempted reply can hit them, and their KV is the real KV of those tokens.

## Alternatives

- **A runner method `preempt(seq, freed)`** that drops the KV and keeps the seed: a fifth C3 method that every runner and wrapper must implement, to keep a seed that `seed=None` does not promise.
- **Plain mlx-lm as the reference, with 0021's near-tie rule at batch 1 too**: loosens rule 1 at batch 1, where an exact reference exists.
- **A slot bound on current lengths** instead of reservations, so preemption also fires on working-tensor pressure: a second preemption trigger and a change to the default behaviour that M1 and M2 benchmarks ran with.
