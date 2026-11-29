# M3-T6: Preemption, and equivalence with a forced preemption

**State:** DONE at `cb07f16`. Read the Result, then run `/ship`.
**Decision record:** [0038](../decisions/0038-preemption.md) (the full design, for agents) · **Spec:** roadmap E11, E6, task M3-T6

## The goal

The engine will admit a request when its prompt fits the KV pool, not its whole reply. When the pool runs out during decode, the newest request pauses, and it continues later with no repeated text.

## The problem

- Decision 0035 reserves the blocks for `prompt + max_tokens` at admission. Most of that space stays empty while a reply is short.
- Without the reservation, a decode can find the pool empty. The scheduler has no legal move for that state now.
- The request state machine, the `req.preempted` event, `ullm_preemptions_total` and the terminal tab exist. The engine never uses them.
- Rule 1: greedy output equals mlx-lm, also after a forced preemption. Rule 2: only the engine thread touches blocks and the runner.
- Decision 0008: a prefill computes bf16 logits that differ from a decode. So a request that prefills again can flip a near-tie.

## How it works

```
 decode step                         same step, engine              later step
 Scheduler.schedule                  Engine._step                   Scheduler.schedule
   rows with a full last block         runner.release(victim)         head = victim, at the front
   more than Free + Cached blocks?     runner.execute(decode plan)    runner.add(victim)
     yes: preempt the newest row                                      prefill prompt + its tokens
     its full blocks get keys                                         (hits on its own blocks)
     free(seq), front of the queue                                    then decode as before
```

1. `Scheduler._fits`, in `src/ullm/core/scheduler.py`, admits the head when its tokens after prefix hits fit. It also keeps one spare block for each row. A request that runs alone needs no spare block. The reservation of decision 0035 goes away.
2. `Scheduler.schedule` makes room before each decode. While the pool cannot give each full row a block, it preempts the newest row.
3. `Request.preempt`, in `src/ullm/core/request.py`, moves the request to PREEMPTED, then to WAITING, and emits `req.preempted`.
4. With the prefix cache on, the victim's full blocks get keys before they are freed. So its next prefill reuses them, and only its last partial block runs again.
5. `Engine._step` releases the victim in the runner before the step runs. When the victim is admitted again, the engine adds the same `SeqId` again.
6. `Request.context` is the prompt plus each token that the request sampled. The next prefill runs it and samples the next token. The stop check and the detokenizer keep their state, so the client gets no repeated text.

A script ran the 10 golden prompts on the real model for 64 tokens. Its result is in `bench/results/m3/preemption-reference/`. It paused each request after 1, 3, 8, 17, 33 and 50 tokens. Against plain mlx-lm, 53 of 60 runs were equal after a full prefill. With reused blocks, 54 of 60 were equal. Against mlx-lm restarted from the same tokens, 60 of 60 runs were equal in both modes.

## What you get at the end

- `ullm serve --kv-pool-gib 4.375 --max-kv-slots 163840 --max-num-seqs 16` with 16 long concurrent prompts. The verifier ran this with prompts of 5,501 to 6,207 tokens, in `bench/results/m3/preemption-serve/`. All 16 replies finished, and `ullm_preemptions_total` was 1.
- `make equivalence` runs a forced preemption through `MLXRunner` at batch 1. The tokens must equal mlx-lm restarted from the same context, with the cache on and off.
- `make equivalence` also runs the engine with a small pool at batch 2, 4 and 8. The trace must show preemptions, and each token must meet decision 0021's near-tie rule.
- The scheduler property test drives small pools on `FakeRunner`. Each reply must equal the reply with a large pool, and no block may leak.
- Unit tests show that the newest row is the victim and goes to the front. Its full blocks become Cached.

What you do not get yet:

- Workload C's stall and the memory waste report come in M3-T9.
- Chunked prefill of a long context comes with E13.

## Where this puts the project

```
M3  █ █ █ █ █ ▓ ░ ░ ░
```

This slice opens M3-T9's memory report and makes a pool smaller than the default safe to use.

## What you approve

- **Release, then add again.** The runner forgets the victim and gets the same `SeqId` again later. This beat a new runner method `preempt` that keeps the seed. It keeps C3 at four methods.
- **Keys for decode blocks at preemption.** This beat a full prefill of the whole context. The measurement shows both are exact against the right reference.
- **The newest row is the victim.** E11 says this. It has the least work to do again.

Open questions, with my recommended answers:

1. What is the reference for rule 1 with a forced preemption? I recommend mlx-lm restarted from the same context, with an exact match at batch 1. Batch 2, 4 and 8 use decision 0021's rule, as now.
2. Does decision 0020's slot bound stay on `prompt + max_tokens`? I recommend yes. Then the default pool almost never preempts, and a smaller pool becomes safe. The other option preempts on the working tensor too, and changes default behaviour.
3. How large is the watermark? I recommend one spare block for each row after admission. So the next decode never preempts. The other options are 2 blocks, as in the synthetic traces, or 1 percent of the pool.
4. Which `cached_tokens` does the reply report after a preemption? I recommend the hits of the first admission. They describe the client's prompt.
5. Does a request without a seed keep its seed after preemption? I recommend no. The runner draws a new seed, and `seed=None` promises no reproducibility. Keeping it needs the new runner method.

## What can go wrong

- A pool that is too small for the batch makes requests pause and start again many times. You see a high `ullm_preemptions_total` and a slow TTFT.
- A long reply that pauses runs a prefill of its whole context again when the cache is off. You see one long prefill step in the terminal.
- With the default pool, you will almost never see a preemption. This is expected while the slot bound of decision 0020 stays.

## Words

| Word | Meaning |
|---|---|
| preemption | The engine stops a running request, frees its blocks, and puts it first in the waiting queue. |
| victim | The running request that the scheduler preempts: the newest one. |
| context | The prompt plus each token that the request sampled. |
| watermark | Spare blocks that admission keeps free for the next decode. |

## Learn from this slice

A preemption trades compute for memory. The engine frees KV that it must compute again later. The prefix cache makes most of that work free, because the victim's own full blocks stay Cached.

The sampler has no state between steps. It draws each token with a key from the seed and the position. So a request that starts again draws the same keys, and only the logits can change.

**Test yourself:** why does the engine never need to preempt when only one request runs?

<details><summary>Answer</summary>

`pool_blocks` refuses a pool that cannot hold one `max_model_len` request. All other blocks are Free or Cached, so one row always gets a block.

</details>

## Result

**DONE.** The proof is VERIFIED at `f404e56`, by the verifier. The review is READY, by two reviewers at `f404e56` and one scoped re-check at `cb07f16`. `make ci` passed at `cb07f16`.

Changes against the plan:

- A request that runs alone needs no spare block. Both reviewers found that a lone request whose context fills the pool never joined. The engine then used a full CPU core. The default server config can reach this state. The fix came with a failing test first.
- A resumed prefill now adds its token to `ullm_generation_tokens_total`.
- The terminal keeps the first `cached_tokens` of a request.
- The cache on and off can take different steps now. So the property test compares each reply that was not cancelled. A cancelled reply must be a prefix of the other reply.
- The figures in decision 0038 come from `bench/results/m3/preemption-reference/` and `bench/results/m3/preemption-serve/`.
- Decision 0038 records a trust boundary. Generated tokens become prefix keys, and M3-T7's salt must cover them.

What is not proven:

- The repeated preemption of one request on the real model. Each real run preempted once.
- The new seed for a request without a seed.

What passes to later slices: M3-T7 salts the decode keys too. M3-T9 measures preemption cost on workload C.

Read these yourself:

- `src/ullm/core/scheduler.py:78`: the loop that preempts. Check that it stops at one row.
- `src/ullm/core/scheduler.py:116`: the admission rule, with the spare block for each row and none for a row alone.
- `src/ullm/core/request.py:129`: how a resumed request keeps its first admission's figures.

