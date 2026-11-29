# M3-T9: benchmarks of the prefix cache, the prefill stall, memory waste and the gather tax

**State:** in build. You approved the four measurement choices. You plug in the Mac before the agent runs the sessions.
**Decision record:** 0042 (the full design, for agents) · **Spec:** roadmap M3-T9 (B2, B3), with E8, E9, E10 and E13

## The goal

You get committed measurements of what M3 built on the real model. They cover the prefix cache on workload B and the prefill stall on workload C. They also cover KV memory waste and the gather tax.

## The problem

- Gate G3 needs the effect of the prefix cache on workload B, committed. No session measures it yet.
- Decisions 0034, 0035 and 0037 give their figures to this task. Nothing measures them now.
- `b.json` has 64 requests. At concurrency 8 and 24 prompts a block, `plan()` makes only 2 blocks from it.
- `plan()` puts the longest requests into the warm-up pool. So C's 7,914-token prompt never gets measured (decision 0041).
- Every figure comes from a committed result (rule 7). The sessions run under B5: AC power, Low Power Mode off.

## How it works

```
bench/make_workload_bc.py ──► b-session.json (256 requests, B's system prompt)
                                      │
bench/groups/m3-b-c4.json, m3-b-c8.json ──► bench.session ──► bench/results/m3/b-c4, b-c8
bench/groups/m3-c-c8.json (in order)    ──► bench.session ──► bench/results/m3/c-c8
                                      │ raw.jsonl, probes.jsonl, ullm-*.jsonl.gz
                                      ▼
            bench.stall ──► stall.md          bench.memory ──► memory.md
scripts/kv_layouts.py ──► bench/results/m3/gather-tax/
```

1. `bench/make_workload_bc.py` also writes `b-session.json`. It has 256 requests with the same system prompt as `b.json`. It takes its questions after C's, so `b.json` and `c.json` do not change.
2. `Group.in_order` gives a plan that sends the whole workload in file order in each block. The warm-up comes from another workload. So C's long prompt arrives while short chats decode.
3. The B groups run uLLM with the cache on and off. They also run mlx-lm with and without its prompt cache. mlx-lm without a cache is the baseline and its twin. The warm-up fills each cache with the system prompt.
4. The C group runs uLLM against mlx-lm without a cache.
5. `bench.stall` reads a C session. For each engine, it gives the longest gap between tokens of the rows that decode while the long prompt waits. It also gives their median gap and the long prompt's TTFT. For uLLM, it gives the long prefill step from the recording.
6. `bench.memory` reads uLLM's recordings. It gives E8 waste and the padding in the working tensor. It also gives the KV bytes that the store and the working tensor hold. The probes give the measured peak footprint.
7. `scripts/kv_layouts.py` runs again on AC at the shapes of workloads B and C.

## What you get at the end

- `make bench-m3`: the three sessions, then the stall, memory and gather-tax reports.
- Results in `bench/results/m3/b-c4/`, `b-c8/`, `c-c8/` and `gather-tax/`.
- New claims rows for the cache effect, the stall, the waste and the gather tax.
- Tests for the in-order plan, the new workload file, the stall analysis and the memory analysis.

What you do not get yet: chunked prefill (E13) removes the stall later. The README table stays as it is.

## Where this puts the project

```
M3  █ █ █ █ █ █ █ █ ▓
```

This slice is the last M3 task. Then you can run `/gate M3`.

## Choices the agent made

You can still change these before `/shiper`.

- A new file `b-session.json` and not a larger `b.json`. A larger `b.json` changes the hash that M3-T8's recordings name.
- The C plan takes its warm-up from workload A. A warm-up from C fills the prefix cache with the prompts that the block measures.
- The memory figures come from the recordings. The engine and the contracts do not change.
- `scripts/kv_layouts.py` keeps its 16,384-slot limit. So 8 rows at 3,328 tokens get no figure, and the report says so.

## What can go wrong

- The sessions take hours. A swap or a power change makes a session INVALID. The agent then runs it again.
- The stall gap is a gap between stream chunks, not between tokens. The detokenizer can hold back a token.

## Words

| Word | Meaning |
|---|---|
| prefill stall | The time that decoding rows wait while one step prefills a long prompt. |
| gather tax | The extra time per decode step that layout A pays for its gather. |
| working tensor | The contiguous K and V of the running batch, padded to the longest row. |
| E8 waste | The unwritten slots in the last block of each block table. |
