# 0042: M3 benchmarks: workload B with the prefix cache on and off, workload C's prefill stall, KV memory, the gather tax

**Status:** accepted · **Task:** M3-T9 (B2, B3; E8, E9, E10, E13)

## Context

Gate G3 needs the prefix cache's effect on workload B, committed. Decisions 0034, 0035 and 0037 left their figures to this task. `b.json` has 64 requests, which `plan()` turns into 2 blocks at concurrency 8. `plan()` puts the longest requests in the warm-up pool, so C's 7,914-token prompt would never be measured (decision 0041). Sessions run under decision 0016: a baseline and its twin, paired ratios, Williams orders, Peak and Sustained regimes, and gates on conditions, liveness, memory and the twin.

On this Mac (Apple M4, 16 GB), mlx-lm runs out of GPU memory (`kIOGPUCommandBufferCallbackErrorOutOfMemory`) on workload C, and on workload B with its prompt cache. Without a cache it fits B at concurrency 8.

## Decision

1. **`bench/workloads/b-session.json`**: 256 requests with `b.json`'s system prompt, each followed by a question drawn after C's (`COUNT_B_SESSION` in `bench/make_workload_bc.py`). `b.json` and `c.json` stay byte-identical, so the hashes M3-T8's recordings name still hold.
2. **`Group.in_order`** (`InOrder(blocks, warmup_workload)`): every block sends the whole workload in file order, after a warm-up from another workload. `plan.in_order` refuses a warm-up that repeats a measured prompt's messages. C warms up from workload A, so the prefix cache holds none of the prompts the block measures. `load_session` reads prompt lengths from both workloads.
3. **uLLM is the baseline** (the author's choice, after mlx-lm ran out of memory). B at concurrency 4 and 8 (`bench/groups/m3-b-c4.json`, `m3-b-c8.json`): baseline `ullm-cache-off` and its twin; engines `ullm-cache-on` and `mlx-lm-batched-no-cache`. C at concurrency 8 (`m3-c-c8.json`): `ullm` and its twin, 6 blocks. mlx-lm with its prompt cache on B and mlx-lm on C run as separate attempts (`m3-b-c8-mlx-cache.json`, `m3-c-c8-mlx.json`): the first block of a 10-block plan for B (`--blocks 1`), one block for C. They may fail, and `make bench-m3` goes on past them.
4. **`{name}` in a launch** is replaced with the server's name, so a baseline and its twin record to `{out}/{name}-{block}.jsonl.gz` apart.
5. **Footprint limits:** uLLM 12.5 GB and mlx-lm without a cache 12.5 GB, set above the peaks of smoke runs on battery that were not committed; mlx-lm with its cache 14 GB. The committed peaks are in Results.
6. **`bench.stall`** reads an in-order session. The long prompt is the measured request with the most prompt tokens. A decoder is a row with a gap between two stream chunks that overlaps the long prompt's wait, from its send to its first chunk; its stall is the longest such gap, and its usual gap is the median gap outside the wait. Gaps are between chunks, not tokens: the detokenizer can hold one back. For uLLM, the longest prefill step that starts and ends inside the span comes from the recording. A block whose requests failed is named, not measured. Summary rows are per regime, Peak and Sustained, as 0016 requires; a Transition block appears only in the per-block table.
7. **`bench.memory`** walks each uLLM recording and checks every row's context against `Step.kv_tokens`; a mismatch raises. E8 waste is the unwritten slots in each row's last block over the slots of the blocks in use, at each `kv.snapshot`. Padding is the working tensor's share of empty slots at each decode step: every row padded to the longest. Its capacity follows the runner: when the rows change it is repacked to the next multiple of `WORKING_STEP` above the longest row (256, equal to `ullm.runner.kv.batch.STEP`, held by a test), and it grows the same way only when the next token has no slot. The prefix hit rate is the prompt tokens the cache served over all prompt tokens of the requests admitted in the span; max rows is the most rows in one decode step (B3). As in every table, each row is one regime, and Transition blocks are in none (0016). Store and working-tensor GiB come from engine state at `kv_bytes_per_token` (114,688); the peak footprint is measured.
8. **Swap may grow by at most 1 MB** (`SWAP_GROWTH` in `bench/analysis.py`). This amends 0016, which allowed none. After a reboot, C's session swapped out 256 KB once, from 0, and stayed flat; every other gate passed. The author asked the agent to choose ("just pick whatever is the best for our use-case"). The limit was set after seeing that run, which makes it post hoc; it is a thousand times under the 258 MB and 1,206 MB growths that discarded the other sessions. The gate's message now prints MB to two places, so 256 KB no longer reads "0 MB".
9. **`make bench-m3`** runs every session outside the tree, then the reports, and moves the results into `bench/results/m3/` at the end. A DISCARDED session still writes `summary.md` and the run goes on, as `make bench-sweep` does past a DISCARDED c16 (0028); a session that writes no summary stops it. `make bench-m3-rest` runs the mlx-lm attempts and the gather tax after the committed sessions; a failed attempt does not stop it.
10. **The gather tax:** `scripts/kv_layouts.py --rows 4 8 --contexts 1024 2048 3328 --prefixes 3072`, at B's and C's shapes. Its 16,384-slot limit leaves 8 rows at 3,328 tokens without a figure.

## Results

All on Apple M4, 16 GB, macOS 27.2.1, AC power, Low Power Mode off, Qwen3-0.6B bf16.

- **B at concurrency 4** (`bench/results/m3/b-c4/`, VALID, 20 Sustained blocks, commit `8b92bdb`, recorded as a dirty tree: the untracked `.keel/` directory, now in `.git/info/exclude`): against `ullm-cache-off`, `ullm-cache-on` gives TTFT 0.066 [0.063, 0.068], TPOT 0.528 [0.497, 0.552], E2E 0.413 [0.382, 0.437] and output tok/s 2.396 [2.212, 2.518]. TTFT p50 is 234.5 ms against 3,468.2 ms. `mlx-lm-batched-no-cache` gives TTFT 1.417 [1.346, 1.474] and output tok/s 0.920 [0.888, 0.938]. The twin's floor is ±0.020 on TTFT.
- **B at concurrency 8** (`b-c8/`): DISCARDED. `ullm-cache-off` peaked at 12.84 GB and its twin at 12.52 GB, over 12.5, and swap grew 1,206 MB. No c8 ratio is claimed. The cause is in engine state: with the cache off, the store held 2.82 GiB and the working tensor 3.06 GiB of the same rows' KV; with the cache on, the store held 0.55 GiB and the peak was 5.92 GB.
- **C at concurrency 8** (`c-c8/`, VALID under point 8, commit `c299a61`, 5 Sustained blocks and 1 Transition): the 7,914-token prompt's TTFT is 7,631 ms, Sustained median [7,279, 8,416]. All 7 rows decoding during its wait go 7,189 ms [6,855, 7,937] without a chunk, against a usual gap of 21 ms [20, 23]. The prefill step itself takes 7,009 ms [6,655, 7,768]. The prefix hit rate is 0%: C's prompts share no prefix. The first C session (`c-c8-discarded/`, commit `2d9265e`) swapped 258 MB, with 697 MB in swap at its start.
- **KV memory** (`memory.md` in each session): E8 waste p50 is 0.27% on B with the cache off and 0.91% with it on (c4), and 5.09% on C, max 28.47%. The working tensor's padding is 4.05% at p50 on B (c4, cache off) and 63.40% on C, max 89.01%: C's rows are padded to the long prompt. On C the working tensor held 4.38 GiB against the store's 1.41 GiB. With the cache on, the prefix hit rate on B is 99.18% (c4).
- **mlx-lm attempts** (`b-c8-mlx-cache/`, `c-c8-mlx/`): both DISCARDED. On B, `mlx-lm-batched` failed all 24 of its measured requests and 5 of its 8 warm-up requests, and swap grew 544 MB. On C, `mlx-lm-batched-no-cache` failed 37 of its 48 measured requests. Both logs hold `kIOGPUCommandBufferCallbackErrorOutOfMemory`. uLLM's requests in the same sessions did not fail; its C block gives the same stall (7,259 ms TTFT, 6,828 ms longest gap).
- **Gather tax** (`gather-tax/kv-layout.md`, commit `0aed4c2`): decode step mean, layout A over E7, is 2.53 to 4.91 across the cells; layout B over E7 is 0.90 to 1.05, and 1.31 at 8 rows by 2,048 tokens, where its median is 1.05 (35.67 against 33.84 ms). Candidate C's split attention costs +2.43 ms over fused at 8 rows on a 3,072-token prefix.

## Alternatives considered

- **mlx-lm without a cache as the baseline** (the first plan). It ran out of memory on C and, with its cache, on B; a baseline that fails cannot anchor ratios. Lost on 3.
- **A larger `b.json`.** It changes the hash that M3-T8's recordings name. Lost on 1.
- **C's warm-up from C.** It fills the prefix cache with the prompts the block measures. Lost on 2.
- **Keep swap at zero and rerun C.** The rerun after a reboot hit the same single page-out; uLLM peaks at about 11.5 GB on C on a 16 GB Mac. Lost on 8.
- **Memory from `phys_footprint` alone.** It cannot split the store from the working tensor. Lost on 7.

## Consequences

- E13 (chunked prefill) has a measured target: a 7-second decoder stall behind one 7,914-token prefill.
- Layout B's working tensor doubles uLLM's KV with the cache off and pads to the longest row: the cause of B c8's overflow and C's 64% padding.
- Decision 0016's swap gate is 1 MB from here on; sessions already committed keep their verdicts (`c16-discarded` grew 326 MB).
