# M7-T1: Final benchmark matrix

**State:** harness built, verified and reviewed. The task stays open until every session runs (`make bench-m7 S=...`, a few at a sitting) and `make bench-m7-report` copies them in.
**Decision record:** [0055](../decisions/0055-final-benchmark-matrix.md) (the full design, for agents) · **Spec:** roadmap M7-T1 (B2, B3, B4, B5, B6)

## The goal

The bench compares uLLM with every baseline on Qwen3-1.7B. It uses workloads A to D, closed and open loop, and it reports goodput.

## The problem

- `bench.session` sends closed loop or a recorded trace. It cannot send Poisson arrivals at a fixed rate.
- `bench.analysis` does not compute goodput.
- vllm-mlx, vllm-metal and Ollama are not in any group. None of them is installed.
- A group can only use the default model, Qwen3-0.6B.
- Committed sessions keep their `group.json`. A schema change must still read them.
- You chose to build the harness now and run the full matrix after the gates.

## How it works

```
group file (pace, rate, model) ──▶ bench.session ──▶ ullm | mlx_lm | vllm-mlx | vllm-metal | ollama
                                       │ closed: N clients
                                       │ open:   Poisson arrivals, same offsets for each engine
                                       ▼
                                 raw.jsonl ──▶ bench.analysis ──▶ summary.md, goodput, --sweep
```

1. `bench/schema.py`: `Group` gets `pace: "open"`, `rate_per_s` and `model`. `EngineSpec` gets `health`.
2. `bench/session.py`: an open block sends with `open_loop`. The seed is the group seed plus the block, so each engine sees the same arrival times.
3. `bench/analysis.py`: goodput is the share of requests with TTFT ≤ 1,000 ms and TPOT ≤ 50 ms. `--sweep` takes rates as columns.
4. `bench/baselines/<name>/`: one pinned `uv` project each for vllm-mlx and vllm-metal. `scripts/baselines.sh` syncs them and pulls the Ollama model.
5. `bench/groups/m7-*.json`, `bench/m7.py`, `make bench-m7 S="..."` and `make bench-m7-report`: the matrix you chose, run a few sessions at a sitting, every session of one table from one clean commit.

PyPI has `vllm-mlx` 0.6.0 and `vllm-metal` 0.1.0. Ollama 0.40.17 is on this Mac.

## What you get at the end

- `uv run python -m bench.session bench/groups/m7-a-r1.json --smoke --blocks 1 --out <dir>` sends one open-loop block to every engine.
- `scripts/baselines.sh`, then a smoke of each group on Qwen3-1.7B.
- Tests: a group with an open pace and no rate fails to load. Old group files still load. Two engines in one open block get the same arrival offsets. Goodput counts a failed request as a miss and a value on the target as a hit.

What you do not get yet: the B5 run and `bench/results/m7/`. They come after the gates, in this task.

## Where this puts the project

```
M5  █████░   M5-T6 open
M6  █████
M7  ▓░░░░   T1 harness now, B5 run after the gates
```

The next slices are the gates, then M5-T6, then the M7-T1 run, then M7-T2.

## What you approve

- An open pace in the same `Group`, with a check at load. It beat a new type for the load, because a new type breaks every committed `group.json`.
- One goodput target pair in code. It beat a pair in each group file, because two copies can drift.
- A `{model_key}` placeholder, so `ullm serve --model` and `{model}` come from one field.

Questions, with my answers:

1. Rates for the open sweep? I recommend five rates, 0.25 to 1.25 times the uLLM c16 request rate from the smoke. I fix them before the B5 run.
2. Ollama weights? I recommend `qwen3:1.7b-fp16`, because it is the closest to bf16.
3. Ollama parallel sequences? I recommend 16, the same as `ullm --max-num-seqs 16`.

## What can go wrong

- vllm-metal can fail to install on this Mac. Then the record says what the agent tried, and the tables have no vllm-metal row.
- A baseline can ignore `chat_template_kwargs`. Then Qwen3 thinks, and its replies are longer. The first smoke shows this in the token counts.
- At c16, an engine can run out of memory on 16 GB. It then leaves the c16 group, and the record names the error.
- Below the knee, output tok/s equals the offered rate for every engine. TTFT, TPOT and goodput carry the comparison there.

## Words

| Word | Meaning |
|---|---|
| open loop | Requests arrive at random times at a fixed mean rate, however many are open. |
| knee | The rate at which TTFT starts to grow fast. |
| goodput | The share of requests that meet both latency targets. |

## Learn from this slice

Closed loop hides overload. A client waits for its reply before it sends again, so a slow server gets fewer requests. Open loop keeps the arrivals fixed, so the queue shows the overload.

A paired comparison needs the same work. Each engine gets the same prompts at the same offsets in a block, so a ratio compares engines, not luck.

**Test yourself:** why does output tok/s not separate the engines below the knee?

<details><summary>Answer</summary>Every engine finishes the requests as fast as they arrive. The output rate is the offered rate, whatever the engine.</details>

## Result

- 16 groups on Qwen3-1.7B: workload A at c1, c2, c4, c8, c16 and at 0.103, 0.205, 0.308, 0.411 and 0.514 requests/s; B, C and D at c8; three mlx-lm attempts. `make bench-m7 S="..."` runs the named ones; `make bench-m7-report` waits for all 16.
- The matrix runs a few sessions at a sitting, each table from one clean commit, into `M7_RUN`, since it does not fit one stretch of idle time (0055 item 10).
- The first sitting, on bf16, swapped: vllm-mlx and uLLM on D peaked near 12 GB. The headline model is now Qwen3-1.7B 4-bit: the format a Mac runs, Ollama's default, 0.97 GB of weights. On this M4, 4-bit reads prompts as fast as bf16 and decodes 3.0 times faster; 4B and 8B read the longest prompt in 2.1 s and 4.2 s, over the 1 s target. vllm-mlx is capped at `--gpu-memory-utilization 0.6`. The second sitting, on 4-bit, swapped in vllm-metal's turns: vLLM reserved 0.92 of the GPU for KV. vllm-metal now gets uLLM's own pool, 40,960 tokens. Rule 1 holds on 4-bit at batch 1 (10 of 10 prompts). Rates 0.142 to 0.709 requests/s (0055 item 11, findings 12 to 15). The closed A sessions (c1 to c16) are VALID at `e9ad857`. a-r5 swapped in the mlx-lm baseline's turns: `mlx_lm.server` decodes 32 at once and never limits MLX's cache, and the open loop queued past 16. Outside the closed A table, mlx-lm now runs at `--gpu-memory-utilization 0.6` (a flag of `scripts/mlx_lm_server.py`), and the open-loop baseline at `--decode-concurrency 16`. `mlx-lm-batched` leaves the open loop: its prompt cache reached 12.97 GB past the limit (finding 17). In the fifth sitting swap never grew; a-r5 lost one request to an HTTP keep-alive race (httpx and uvicorn both at 5 s), so `bench.session` expires idle connections after 1 s and the open-loop table runs again (finding 18).
- Every baseline installs and serves. vllm-metal needed the release wheels and `--max-model-len 8192`. Ollama needed `reasoning_effort: none` to stop thinking and `OLLAMA_CONTEXT_LENGTH=2048` to fit.
- At c16 the mlx-lm baseline swaps on 16 GB, so c16 compares against uLLM, as you chose. mlx-lm-batched leaves c16, 0.411/s and 0.514/s after it ran out of memory.
- All 16 sessions ran; `bench/results/m7/` holds them and the reports, and its `README.md` explains each gap. The 13 judged sessions are VALID with 0 requests failed and no swap. Under open load uLLM's TTFT is 0.408, 0.227 and 0.119 of mlx-lm's at 0.426, 0.568 and 0.709 requests/s, the lowest median of the five engines, with goodput 55%, 34% and 15% against mlx-lm's 24%, 7% and 4%. vllm-metal decodes faster: its TPOT is 0.577 to 0.745 of mlx-lm's against uLLM's 0.782 to 0.920. D's blocks are all Transition, so M6's D stands. The three mlx-lm attempts failed on Metal memory, as expected (finding 19, claims 67 to 70).
- Proof: VERIFIED (8 of 8 claims). Review: six should-fix items, all fixed.
- The full findings are in [0055](../decisions/0055-final-benchmark-matrix.md).
