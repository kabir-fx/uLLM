# M7 benchmark matrix

The final matrix of decision 0055 on Qwen3-1.7B 4-bit, Apple M4, 16 GB, on AC power, idle. `make bench-m7-report` wrote `closed.md`, `open.md`, `steps.md`, `stall.md`, `memory.md` and `turns.md` from these sessions. Each session's `summary.md` holds its gates, regimes and tables. Ratios are to the session's baseline; every figure states its regime (decision 0016).

| Table | Sessions | Commit | Report |
|---|---|---|---|
| Workload A, closed loop | `a-c1`, `a-c2`, `a-c4`, `a-c8`, `a-c16` | `e9ad857` | `closed.md` (c1 to c8), `a-c16/summary.md`, `a-c*/steps.md` |
| Workload A, open loop | `a-r1` to `a-r5` (0.142 to 0.709 requests/s) | `39a5add` | `open.md` |
| Workloads B to D | `b-c8`, `c-c8`, `d` and the attempts `b-c8-mlx-cache`, `c-c8-mlx`, `d-mlx` | `39a5add` | `b-c8/memory.md`, `c-c8/memory.md`, `c-c8/stall.md`, `d/turns.md` |

The 13 judged sessions are VALID: 0 requests failed, swap never grew past 1 MB, and every twin gate passed. The three attempts are DISCARDED, as 0055 expects.

## Where uLLM is slower, and why

- **TPOT at c2 and c4, closed loop.** uLLM's TPOT is 1.035 [1.015, 1.064] and 1.079 [1.039, 1.107] of mlx-lm's at Sustained. uLLM prefills one prompt per step, and that step holds back every decoding row (M2 claim 31). At c8 it is 0.988, within noise; TTFT at c2 to c8 is 0.728 to 0.556 of mlx-lm's.
- **TPOT under open load, against vllm-metal.** At 0.426 to 0.709 requests/s vllm-metal's TPOT is 0.577 to 0.745 of the baseline's, against uLLM's 0.782 to 0.920. The same prefill step is the cause: at Sustained, other requests' prefill fills a p50 of 0.232, 0.293 and 0.347 of a request's decode span at 0.426, 0.568 and 0.709 requests/s (`a-r3/steps.md` to `a-r5/steps.md`); in `c-c8/stall.md`, 7 decoding rows wait a median 13.7 s (13.3 to 14.1 over 5 blocks) behind one 7,914-token prefill, against a usual gap of 40 ms. vllm-metal's output tok/s at 0.709/s is 1.305 [1.266, 1.483], uLLM's 1.259 [1.181, 1.405]; the intervals overlap.
- **c16.** uLLM is the baseline, since mlx-lm swapped there (0055 finding 6). vllm-metal's TPOT is 0.907 [0.854, 0.941] of uLLM's; its output tok/s is 1.042 [0.974, 1.059]. On TTFT uLLM leads: vllm-mlx's is 2.099, vllm-metal's 1.314 and Ollama's 1.321 of uLLM's.
- **c1.** vllm-metal's TPOT is 0.916 [0.904, 0.935] of mlx-lm's and its output tok/s 1.083; uLLM's are 1.017 (within noise) and 1.022. With one request there is nothing to batch: uLLM decodes as fast as mlx-lm, and vllm-metal faster. vllm-metal's decode pipeline is the cause: it prepares the next step on the CPU while the GPU runs this one. In `c1-vllm-metal/summary.md`, at Peak, with the pipeline off (`VLLM_METAL_DECODE_PIPELINE=0`) vllm-metal's TPOT goes from 0.949 [0.946, 0.951] to 1.057 [1.051, 1.061] of mlx-lm's, against uLLM's 1.010 [1.006, 1.012]; turning off its GQA decode kernel or its native sampling leaves it at 0.949. uLLM evaluates each step before it builds the next (rule 4), so it has no such overlap. That session ran 6 of its 42 blocks by design, so its liveness gate failed and its header reads DISCARDED; 3 blocks were Peak and its other gates passed (0055 finding 22).

## Gaps in the matrix

- **D has no table.** All three blocks are Transition: the replay's paced turns leave the GPU partly idle, so no block is Peak or Sustained, as in the first sitting on bf16 (0055 finding 12). The per-block lines are in `d/raw.jsonl`. M6's committed D result (`bench/results/m6/d/`, Qwen3-0.6B) stands, as the author accepted (0055 finding 21).
- **The low rates have few classified blocks.** At 0.142/s, 3 of 10 blocks are Peak and 7 Transition; at 0.284/s, 1 Peak, 3 Sustained and 6 Transition. Below the knee the GPU runs partly idle: 26 to 53% busy at 0.142/s in the fifth sitting (finding 18). In `open.md` a column with one block has no interval.
- **`mlx-lm-batched` is not in the open loop or at c16.** Its prompt cache ran it out of Metal memory (findings 6, 8 and 17). In the closed loop it is within noise of the mlx-lm baseline at c1 to c8, since workload A shares no prefixes.
- **The attempts.** With MLX limited to 0.6 of the working set, mlx-lm still failed on Metal with "Insufficient Memory": `mlx-lm-batched-no-cache` 38 requests on C, `mlx-lm-batched` 28 on B and 11 on D, and swap grew 806, 147 and 1,575 MB. So B to D compare uLLM with its cache on against uLLM with it off. In `b-c8`, the capped `mlx-lm-batched-no-cache` served all requests: TTFT 1.201 [1.178, 1.374] of uLLM's with the cache off.
- **Two commits.** The closed table ran at `e9ad857`, the rest at `39a5add`. Between them only `bench/groups/m7-a-r*` and the B to D groups, `scripts/mlx_lm_server.py`, `bench/m7.py` and the load generator's idle-connection expiry in `bench/session.py` changed (findings 17 and 18); no closed-table group did.
- **vllm-mlx's warm prefix cache.** Each vllm-mlx server in workload A loaded 1.5 to 1.9 GB of prefix cache saved by earlier runs, since vllm-mlx 0.6.0 keeps its cache on disk by default. Every hit in its logs fell on a warm-up request, none on a measured one; each server started with up to 1.9 GB loaded (0055 finding 20).
- **The lid.** In `a-r2` the lid was closed for all 61 probes. The conditions gate does not require the lid open, and that session passed every gate.
